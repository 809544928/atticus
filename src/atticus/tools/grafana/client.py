"""Grafana HTTP client for dashboard and panel data queries."""

from __future__ import annotations

import logging
import re
import statistics
from typing import Any, Optional
from urllib.parse import parse_qs, quote, urlparse

import httpx

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

# Panels that don't carry queryable time-series data
_SKIP_PANEL_TYPES = frozenset({
    "row", "text", "news", "dashlist", "alertlist",
    "annolist", "welcome", "pluginlist",
})

# Max data points per series to keep context manageable
_MAX_POINTS_PER_SERIES = 120


def parse_dashboard_url(url: str) -> dict[str, Any]:
    """Extract uid, orgId, from/to, and template variables from a Grafana dashboard URL.

    Supports:
      /d/{uid}/...
      /d/{uid}?...

    Template variables are extracted from ``var-<name>=<value>`` query parameters.

    Returns dict with keys: uid, org_id, time_from, time_to, variables.
    Raises ValueError when uid cannot be extracted.
    """
    parsed = urlparse(url)
    path = parsed.path

    match = re.search(r"/d/([^/?#]+)", path)
    if not match:
        raise ValueError(f"Cannot extract dashboard UID from URL: {url}")

    uid = match.group(1)
    qs = parse_qs(parsed.query)

    variables: dict[str, str] = {}
    for key, values in qs.items():
        if key.startswith("var-") and values:
            var_name = key[4:]  # strip "var-" prefix
            variables[var_name] = values[0]

    return {
        "uid": uid,
        "org_id": qs.get("orgId", ["1"])[0],
        "time_from": qs.get("from", ["now-3h"])[0],
        "time_to": qs.get("to", ["now"])[0],
        "variables": variables,
    }


def _downsample(points: list[list], max_points: int = _MAX_POINTS_PER_SERIES) -> list[list]:
    if len(points) <= max_points:
        return points
    step = max(1, len(points) // max_points)
    sampled = points[::step]
    if sampled and sampled[-1] != points[-1]:
        sampled.append(points[-1])
    return sampled[:max_points]


def _summarize_series(values: list[float]) -> dict[str, Optional[float]]:
    """Compute min/max/avg/p50/p99 for a numeric series."""
    clean = [v for v in values if v is not None]
    if not clean:
        return {"min": None, "max": None, "avg": None, "p50": None, "p99": None}
    sorted_vals = sorted(clean)
    n = len(sorted_vals)
    return {
        "min": sorted_vals[0],
        "max": sorted_vals[-1],
        "avg": round(statistics.mean(sorted_vals), 4),
        "p50": sorted_vals[n // 2],
        "p99": sorted_vals[min(int(n * 0.99), n - 1)],
    }


_VAR_PATTERN = re.compile(
    r"\$\{([A-Za-z_]\w*)\}"   # ${varName}
    r"|\$([A-Za-z_]\w*)"       # $varName (but not $__ handled separately)
)


def _substitute_vars(text: str, var_map: dict[str, str]) -> str:
    """Replace $varName and ${varName} placeholders in *text*."""
    if not var_map:
        return text

    def _replacer(m: re.Match) -> str:
        name = m.group(1) or m.group(2)
        return var_map.get(name, m.group(0))

    return _VAR_PATTERN.sub(_replacer, text)


def _substitute_target_vars(target: dict[str, Any], var_map: dict[str, str]) -> dict[str, Any]:
    """Deep-substitute template variables in a query target dict.

    Handles string fields commonly containing variables: ``expr``,
    ``query``, ``rawSql``, ``legendFormat``, and ``range``.
    """
    result = {**target}
    for key in ("expr", "query", "rawSql", "legendFormat", "range"):
        val = result.get(key)
        if isinstance(val, str) and ("$" in val):
            result[key] = _substitute_vars(val, var_map)
    return result


def _estimate_interval(time_from: str, time_to: str) -> str:
    """Estimate a reasonable scrape interval from the time range.

    Grafana uses ``$__interval`` based on the pixel width and range.
    We approximate with simple heuristics since we don't know the pixel width.
    """
    range_seconds = _parse_relative_seconds(time_from, time_to)
    if range_seconds <= 3600:        # ≤ 1h
        return "15s"
    if range_seconds <= 21600:       # ≤ 6h
        return "1m"
    if range_seconds <= 86400:       # ≤ 1d
        return "2m"
    if range_seconds <= 604800:      # ≤ 7d
        return "5m"
    return "15m"


def _parse_relative_seconds(time_from: str, time_to: str) -> int:
    """Parse Grafana relative time strings (e.g. ``now-2d``) into a range in seconds."""
    _UNIT_MAP = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "M": 2592000, "y": 31536000}

    def _to_offset(s: str) -> int:
        s = s.strip()
        if s == "now":
            return 0
        m = re.match(r"now-(\d+)([smhdwMy])", s)
        if m:
            return int(m.group(1)) * _UNIT_MAP.get(m.group(2), 1)
        return 0

    return abs(_to_offset(time_from) - _to_offset(time_to))


def _builtin_grafana_vars(time_from: str, time_to: str, interval: str) -> dict[str, str]:
    """Provide sensible defaults for Grafana built-in variables."""
    range_seconds = _parse_relative_seconds(time_from, time_to)
    range_str = f"{range_seconds}s"
    rate_interval = interval  # close enough for API queries
    return {
        "__interval": interval,
        "__interval_ms": str(int(re.match(r"(\d+)", interval).group(1)) * (1000 if interval.endswith("s") else 60000 if interval.endswith("m") else 1)),
        "__rate_interval": rate_interval,
        "__range": range_str,
        "__range_s": str(range_seconds),
        "__range_ms": str(range_seconds * 1000),
    }


class GrafanaClient:
    """HTTP client for Grafana API operations.

    Auth via Service Account Token (Bearer).
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
        timeout: float = 30.0,
    ):
        self.base_url = (
            base_url
            or getattr(dynamic_settings, "grafana_base_url", "")
            or ""
        ).rstrip("/")
        self.token = (
            (token or getattr(dynamic_settings, "grafana_service_account_token", "") or "")
            .strip()
        )
        self._timeout = timeout
        self._client: Optional[httpx.AsyncClient] = None

    def _get_client(self) -> httpx.AsyncClient:
        """Return an AsyncClient bound to the current event loop, recreating if needed."""
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if self._client is not None:
            if loop is not None and not loop.is_closed():
                return self._client
            try:
                self._client = None
            except Exception:
                pass

        self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _url(self, path: str) -> str:
        if not self.base_url:
            raise RuntimeError("Grafana base URL not configured (grafana_base_url).")
        if not path.startswith("/"):
            path = "/" + path
        return f"{self.base_url}{path}"

    def ensure_base_url_from(self, dashboard_url: str) -> None:
        """If base_url is not configured, infer it from the dashboard URL scheme+host."""
        if self.base_url:
            return
        parsed = urlparse(dashboard_url)
        if parsed.scheme and parsed.netloc:
            self.base_url = f"{parsed.scheme}://{parsed.netloc}"
            logger.debug("Inferred Grafana base URL from dashboard URL: %s", self.base_url)

    async def _request(
        self,
        method: str,
        path: str,
        org_id: Optional[str] = None,
        **kwargs,
    ) -> dict[str, Any]:
        if not self.token:
            raise RuntimeError("Grafana service account token not configured (grafana_service_account_token).")
        headers = kwargs.pop("headers", {})
        headers["Authorization"] = f"Bearer {self.token}"
        if org_id is not None:
            headers["X-Grafana-Org-Id"] = str(org_id)
        url = self._url(path)
        response = await self._get_client().request(method, url, headers=headers, **kwargs)
        response.raise_for_status()
        return response.json()

    # ------------------------------------------------------------------
    # Dashboard API
    # ------------------------------------------------------------------

    async def get_dashboard(self, uid: str, org_id: Optional[str] = None) -> dict[str, Any]:
        """GET /api/dashboards/uid/{uid} → full dashboard model.

        Pass org_id when the instance uses multiple orgs (from URL orgId param).
        """
        return await self._request("GET", f"/api/dashboards/uid/{uid}", org_id=org_id)

    def extract_panels(self, dashboard_json: dict[str, Any]) -> list[dict[str, Any]]:
        """Flatten all panels (including those nested inside rows)."""
        dashboard = dashboard_json.get("dashboard", dashboard_json)
        panels = dashboard.get("panels", [])
        result: list[dict[str, Any]] = []
        for p in panels:
            if p.get("type") == "row":
                for child in p.get("panels", []):
                    result.append(child)
            else:
                result.append(p)
        return result

    def filter_queryable_panels(self, panels: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep only panels that have targets and are not decorative."""
        queryable: list[dict[str, Any]] = []
        for p in panels:
            ptype = p.get("type", "")
            if ptype in _SKIP_PANEL_TYPES:
                continue
            targets = p.get("targets")
            if not targets:
                continue
            queryable.append(p)
        return queryable

    # ------------------------------------------------------------------
    # Data Query API
    # ------------------------------------------------------------------

    async def query_panel_data(
        self,
        panel: dict[str, Any],
        time_from: str,
        time_to: str,
        dashboard_json: Optional[dict[str, Any]] = None,
        org_id: Optional[str] = None,
        url_variables: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Query data for a single panel via /api/ds/query.

        Uses the panel's targets + datasource definition.
        Template variables ($var / ${var}) in target expressions are substituted
        using *url_variables* (from dashboard URL ``var-xxx`` params) merged with
        the dashboard's saved ``templating.current`` defaults.

        Returns structured result with series data and summary stats.
        """
        targets = panel.get("targets", [])
        if not targets:
            return {"panel_id": panel.get("id"), "error": "No targets defined"}

        var_map = self._build_variable_map(dashboard_json, url_variables)
        interval = _estimate_interval(time_from, time_to)
        builtin_vars = _builtin_grafana_vars(time_from, time_to, interval)
        var_map.update(builtin_vars)

        ds = self._resolve_datasource(panel, dashboard_json)
        raw_uid = ds.get("uid", "")
        ds_uid, ds_type = await self._resolve_datasource_uid_type(raw_uid, org_id)

        queries = []
        for idx, t in enumerate(targets):
            if t.get("hide"):
                continue
            q = {**t}
            q.setdefault("refId", chr(65 + idx))
            if ds_uid:
                q["datasource"] = {"uid": ds_uid, "type": ds_type}
            if var_map:
                q = _substitute_target_vars(q, var_map)
            queries.append(q)

        if not queries:
            return {"panel_id": panel.get("id"), "error": "All targets hidden"}

        payload: dict[str, Any] = {
            "queries": queries,
            "from": time_from,
            "to": time_to,
        }

        try:
            raw = await self._request("POST", "/api/ds/query", json=payload, org_id=org_id)
        except httpx.HTTPStatusError as e:
            logger.warning(
                "Panel %s (%s) query failed: %s",
                panel.get("id"), panel.get("title", ""), e,
            )
            hint = ""
            if e.response.status_code == 404:
                hint = " 可能原因：Token 无该仪表盘/数据源权限（Grafana 常对无权限返回 404）；或为多组织实例时未带正确 orgId。"
            return {
                "panel_id": panel.get("id"),
                "title": panel.get("title", ""),
                "error": f"HTTP {e.response.status_code}{hint}",
            }
        except Exception as e:
            logger.warning("Panel %s query error: %s", panel.get("id"), e)
            return {
                "panel_id": panel.get("id"),
                "title": panel.get("title", ""),
                "error": str(e),
            }

        return self._format_query_result(panel, raw)

    def _resolve_datasource(
        self,
        panel: dict[str, Any],
        dashboard_json: Optional[dict[str, Any]] = None,
    ) -> dict[str, str]:
        """Resolve datasource uid/type from panel or dashboard templating."""
        ds = panel.get("datasource") or {}
        if isinstance(ds, str):
            ds = {"uid": ds}

        uid = ds.get("uid", "")

        # Handle template variable references like ${DS_PROMETHEUS}
        if uid.startswith("${") or uid.startswith("$"):
            uid = self._resolve_template_var(uid, dashboard_json)
            ds = {**ds, "uid": uid}

        return ds

    async def _resolve_datasource_uid_type(
        self,
        ds_uid_or_name: str,
        org_id: Optional[str] = None,
    ) -> tuple[str, str]:
        """Resolve datasource UID and type. Panel may store name (e.g. prometheus-ops-k8s);
        /api/ds/query requires real uid. Try GET by uid first, then by name."""
        if not ds_uid_or_name:
            return "", ""

        # Try by UID first (GET /api/datasources/uid/:uid)
        try:
            data = await self._request(
                "GET",
                f"/api/datasources/uid/{ds_uid_or_name}",
                org_id=org_id,
            )
            return (data.get("uid") or ds_uid_or_name, data.get("type") or "")
        except httpx.HTTPStatusError:
            pass

        # Fallback: try by name (GET /api/datasources/name/:name)
        try:
            name_encoded = quote(ds_uid_or_name, safe="-_.~")
            data = await self._request(
                "GET",
                f"/api/datasources/name/{name_encoded}",
                org_id=org_id,
            )
            return (data.get("uid") or ds_uid_or_name, data.get("type") or "")
        except httpx.HTTPStatusError:
            logger.debug(
                "Could not resolve datasource uid/type for %r, using as uid",
                ds_uid_or_name,
            )
        return (ds_uid_or_name, "")

    @staticmethod
    def _resolve_template_var(
        var_ref: str,
        dashboard_json: Optional[dict[str, Any]],
    ) -> str:
        """Try to resolve a $var or ${var} from dashboard templating.current."""
        if not dashboard_json:
            return var_ref
        var_name = var_ref.strip("${}").strip()
        dashboard = dashboard_json.get("dashboard", dashboard_json)
        templating = dashboard.get("templating", {})
        for tpl in templating.get("list", []):
            if tpl.get("name") == var_name:
                current = tpl.get("current", {})
                val = current.get("value", "")
                if isinstance(val, str) and val:
                    return val
                if isinstance(val, list) and val:
                    return val[0]
        return var_ref

    @staticmethod
    def _build_variable_map(
        dashboard_json: Optional[dict[str, Any]],
        url_variables: Optional[dict[str, str]] = None,
    ) -> dict[str, str]:
        """Build a merged variable map for template substitution.

        Priority (highest wins): URL ``var-xxx`` params > dashboard ``templating.current``.
        """
        var_map: dict[str, str] = {}

        if dashboard_json:
            dashboard = dashboard_json.get("dashboard", dashboard_json)
            templating = dashboard.get("templating", {})
            for tpl in templating.get("list", []):
                name = tpl.get("name", "")
                if not name:
                    continue
                current = tpl.get("current", {})
                val = current.get("value", "")
                if isinstance(val, str) and val:
                    var_map[name] = val
                elif isinstance(val, list) and val:
                    var_map[name] = val[0]

        if url_variables:
            var_map.update(url_variables)

        return var_map

    def _format_query_result(
        self,
        panel: dict[str, Any],
        raw: dict[str, Any],
    ) -> dict[str, Any]:
        """Parse /api/ds/query response into a structured result."""
        panel_id = panel.get("id")
        title = panel.get("title", "")
        panel_type = panel.get("type", "")

        series_list: list[dict[str, Any]] = []
        results = raw.get("results", {})

        for ref_id, ref_data in results.items():
            frames = ref_data.get("frames", [])
            for frame in frames:
                schema = frame.get("schema", {})
                data = frame.get("data", {})
                fields = schema.get("fields", [])
                values_list = data.get("values", [])

                time_idx = None
                value_fields: list[tuple[int, dict]] = []
                for i, f in enumerate(fields):
                    ftype = f.get("type", "")
                    if ftype == "time":
                        time_idx = i
                    elif ftype in ("number", "float64", "int64", "uint64"):
                        value_fields.append((i, f))

                if time_idx is None or not value_fields:
                    continue

                timestamps = values_list[time_idx] if time_idx < len(values_list) else []

                for val_idx, field_meta in value_fields:
                    vals = values_list[val_idx] if val_idx < len(values_list) else []
                    name = field_meta.get("name", ref_id)
                    labels = field_meta.get("labels", {})
                    if labels:
                        label_str = ", ".join(f"{k}={v}" for k, v in labels.items())
                        name = f"{name}{{{label_str}}}"

                    points = list(zip(timestamps, vals))
                    points = _downsample(points)

                    numeric_vals = [v for _, v in points if v is not None]
                    summary = _summarize_series(numeric_vals)

                    series_list.append({
                        "name": name,
                        "labels": labels,
                        "summary": summary,
                        "point_count": len(points),
                        "points": points,
                    })

        return {
            "panel_id": panel_id,
            "title": title,
            "type": panel_type,
            "series_count": len(series_list),
            "series": series_list,
        }
