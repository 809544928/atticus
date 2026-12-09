/**
 * 工单管理页样式：以 specs/ticket-system/prototype.html 为像素级基准。
 *
 * 因伪元素 / :hover / @keyframes / color-mix() 等无法用内联 CSSProperties 表达，
 * 统一以一段作用域化 CSS 字符串承载（`.atk-ticket` 前缀），通过 <style> 注入一次。
 */

export const v = (name: string) => `var(${name})`;

export const TICKET_CSS = `
.atk-ticket *{box-sizing:border-box}
.atk-ticket .main{display:flex;flex-direction:column;min-width:0;height:calc(100vh - 64px);background:var(--color-white);overflow:hidden;font-size:var(--text-base);color:var(--color-black)}

/* 状态色板 */
.atk-ticket .s-analysis{--s:var(--color-info)}
.atk-ticket .s-confirm{--s:var(--color-warning)}
.atk-ticket .s-verify{--s:var(--color-verify)}
.atk-ticket .s-closed{--s:var(--color-success)}
.atk-ticket .s-failed{--s:var(--color-error)}

/* 顶部标题 + KPI */
.atk-ticket .topbar{padding:var(--space-xl) var(--space-2xl) var(--space-md);flex:none}
.atk-ticket .topbar .h{display:flex;align-items:flex-end;justify-content:space-between;gap:16px}
.atk-ticket .topbar h1{font-size:var(--text-2xl);font-weight:700;letter-spacing:-.3px;margin:0}
.atk-ticket .topbar .sub{color:var(--color-gray);font-size:var(--text-sm);margin-top:3px}
.atk-ticket .btn{border:none;cursor:pointer;font-family:inherit;font-size:var(--text-sm);border-radius:var(--radius-sm);padding:9px 16px;font-weight:600;display:inline-flex;align-items:center;gap:7px;transition:all .16s;white-space:nowrap}
.atk-ticket .btn-primary{background:var(--color-primary);color:#fff;box-shadow:0 4px 12px rgba(108,92,231,.28)}
.atk-ticket .btn-primary:hover{background:var(--color-primary-hover);transform:translateY(-1px);box-shadow:0 6px 18px rgba(108,92,231,.36)}
.atk-ticket .btn-ghost{background:var(--color-off-white);color:var(--color-black)}
.atk-ticket .btn-ghost:hover{background:var(--color-gray-light)}
.atk-ticket .btn-line{background:#fff;border:1px solid var(--color-gray-light);color:var(--color-black)}
.atk-ticket .btn-line:hover{border-color:var(--color-primary);color:var(--color-primary)}
.atk-ticket .btn-sm{padding:6px 12px;font-size:13px}
.atk-ticket .btn[disabled]{opacity:.5;cursor:not-allowed;transform:none}

.atk-ticket .kpis{display:flex;gap:var(--space-sm);margin-top:var(--space-lg);flex-wrap:wrap}
.atk-ticket .kpi{flex:1;min-width:150px;border:1px solid var(--color-gray-light);border-radius:var(--radius-md);padding:12px 16px;background:#fff;position:relative;overflow:hidden;cursor:pointer;transition:all .18s}
.atk-ticket .kpi::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--s,var(--color-gray-light))}
.atk-ticket .kpi:hover{transform:translateY(-2px);box-shadow:var(--shadow-md)}
.atk-ticket .kpi.sel{border-color:var(--s,var(--color-primary));background:color-mix(in srgb,var(--s,var(--color-primary)) 6%,#fff)}
.atk-ticket .kpi .n{font-size:24px;font-weight:800;line-height:1;font-variant-numeric:tabular-nums;letter-spacing:-1px}
.atk-ticket .kpi .l{display:flex;align-items:center;gap:7px;margin-top:7px;color:var(--color-gray);font-size:var(--text-xs)}
.atk-ticket .kpi .dot{width:7px;height:7px;border-radius:50%;background:var(--s,var(--color-gray))}

/* 强化筛选栏 */
.atk-ticket .filters{padding:var(--space-md) var(--space-2xl);border-top:1px solid var(--color-gray-light);border-bottom:1px solid var(--color-gray-light);background:var(--color-sidebar);flex:none}
.atk-ticket .frow{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.atk-ticket .frow+.frow{margin-top:10px}
.atk-ticket .search{display:flex;align-items:center;gap:8px;background:#fff;border:1px solid var(--color-gray-light);border-radius:var(--radius-sm);padding:8px 12px;flex:1;min-width:300px;transition:all .15s}
.atk-ticket .search:focus-within{border-color:var(--color-primary);box-shadow:0 0 0 3px var(--color-primary-light)}
.atk-ticket .search input{border:none;background:none;outline:none;font-family:inherit;font-size:var(--text-sm);width:100%}
.atk-ticket .search .scope{font-size:11px;color:var(--color-gray);font-family:var(--font-mono);background:var(--color-off-white);padding:2px 8px;border-radius:4px;white-space:nowrap}
.atk-ticket .fsel{position:relative}
.atk-ticket .fsel>button{display:flex;align-items:center;gap:7px;background:#fff;border:1px solid var(--color-gray-light);border-radius:var(--radius-sm);padding:8px 12px;font-family:inherit;font-size:var(--text-sm);cursor:pointer;color:#3a3a3c;transition:all .15s}
.atk-ticket .fsel>button:hover{border-color:var(--color-primary)}
.atk-ticket .fsel>button.has{border-color:var(--color-primary);color:var(--color-primary);background:var(--color-primary-light);font-weight:600}
.atk-ticket .fsel>button .cap{font-size:11px;color:var(--color-gray)}
.atk-ticket .fsel>button.has .cap{color:var(--color-primary)}
.atk-ticket .fsel>button .arr{font-size:10px;opacity:.5}
.atk-ticket .fpop{position:absolute;top:calc(100% + 6px);left:0;z-index:20;background:#fff;border:1px solid var(--color-gray-light);border-radius:var(--radius-sm);box-shadow:var(--shadow-lg);padding:6px;min-width:170px;max-height:320px;overflow-y:auto}
.atk-ticket .fpop .opt{display:flex;align-items:center;gap:8px;padding:7px 10px;border-radius:6px;cursor:pointer;font-size:13px;color:#3a3a3c;white-space:nowrap}
.atk-ticket .fpop .opt:hover{background:var(--color-off-white)}
.atk-ticket .fpop .opt.on{color:var(--color-primary);font-weight:600;background:var(--color-primary-light)}
.atk-ticket .fpop .opt>span{font-size:18px;line-height:1;color:var(--color-gray);display:inline-flex;align-items:center;flex:none}
.atk-ticket .fpop .opt.on>span{color:var(--color-primary)}
.atk-ticket .quick{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.atk-ticket .chip{font-size:13px;padding:6px 13px;border-radius:20px;border:1px solid var(--color-gray-light);background:#fff;cursor:pointer;font-weight:500;color:#48484a;transition:all .15s;display:flex;align-items:center;gap:6px}
.atk-ticket .chip:hover{border-color:var(--color-primary);color:var(--color-primary)}
.atk-ticket .chip.on{background:var(--color-primary);border-color:var(--color-primary);color:#fff;font-weight:600;box-shadow:0 3px 10px rgba(108,92,231,.25)}
.atk-ticket .chip .av{width:16px;height:16px;border-radius:50%;background:linear-gradient(135deg,#FF9500,#FF3B30);display:inline-block}
.atk-ticket .fdivider{width:1px;height:22px;background:var(--color-gray-light);margin:0 2px}
.atk-ticket .fmeta{margin-left:auto;display:flex;align-items:center;gap:14px;font-size:13px;color:var(--color-gray)}
.atk-ticket .fmeta .sortby{display:flex;align-items:center;gap:6px;cursor:pointer}
.atk-ticket .fmeta .sortby b{color:var(--color-black)}
.atk-ticket .clearf{color:var(--color-primary);cursor:pointer;font-size:13px;font-weight:600}
.atk-ticket .activef{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.atk-ticket .activef .tag{display:flex;align-items:center;gap:6px;font-size:12px;background:var(--color-primary-light);color:var(--color-primary);border-radius:20px;padding:3px 6px 3px 11px;font-weight:600}
.atk-ticket .activef .tag b{font-weight:700}
.atk-ticket .activef .tag .x{cursor:pointer;width:15px;height:15px;border-radius:50%;background:rgba(108,92,231,.18);display:grid;place-items:center;font-size:10px}

/* 列表 */
.atk-ticket .listwrap{flex:1;overflow-y:auto;padding:var(--space-md) var(--space-2xl) var(--space-2xl)}
.atk-ticket .thead{display:grid;grid-template-columns:78px 1fr 130px 120px 150px 130px 96px;gap:14px;padding:8px 18px;font-size:12px;color:var(--color-gray);font-weight:600;position:sticky;top:0;background:var(--color-white);z-index:5}
.atk-ticket .thead .sortable{cursor:pointer;display:flex;align-items:center;gap:4px}
.atk-ticket .thead .sortable:hover{color:var(--color-primary)}
.atk-ticket .trow{display:grid;grid-template-columns:78px 1fr 130px 120px 150px 130px 96px;gap:14px;align-items:center;background:#fff;border:1px solid var(--color-gray-light);border-radius:var(--radius-md);padding:14px 18px;margin-bottom:8px;cursor:pointer;position:relative;overflow:hidden;transition:all .16s;animation:atk-rise .4s ease backwards}
@keyframes atk-rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.atk-ticket .trow::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--s)}
.atk-ticket .trow:hover{box-shadow:var(--shadow-md);border-color:color-mix(in srgb,var(--s) 45%,var(--color-gray-light));transform:translateX(2px)}
.atk-ticket .trow.active{border-color:var(--s);box-shadow:0 0 0 3px color-mix(in srgb,var(--s) 16%,transparent),var(--shadow-md)}
.atk-ticket .prio{font-size:11px;font-weight:800;font-family:var(--font-mono);padding:3px 9px;border-radius:5px;letter-spacing:.3px;width:fit-content}
.atk-ticket .prio.p0{background:rgba(255,59,48,.12);color:var(--color-error)}
.atk-ticket .prio.p1{background:rgba(255,149,0,.14);color:var(--color-warning)}
.atk-ticket .prio.p2{background:rgba(0,122,255,.12);color:var(--color-info)}
.atk-ticket .prio.p3{background:var(--color-off-white);color:var(--color-gray)}
.atk-ticket .tmain{min-width:0}
.atk-ticket .tmain .tt{font-size:var(--text-base);font-weight:600;line-height:1.4;margin-bottom:5px;display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical;overflow:hidden}
.atk-ticket .tmain .sub{display:flex;align-items:center;gap:10px;color:var(--color-gray);font-size:12px;flex-wrap:nowrap;min-width:0}
.atk-ticket .tmain .sub .id{font-family:var(--font-mono);flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.atk-ticket .tmain .sub .src{font-family:var(--font-mono);background:var(--color-off-white);padding:1px 7px;border-radius:4px;color:#48484a;flex:none;white-space:nowrap}
.atk-ticket .tmain .sub .tag-mini{font-size:11px;background:var(--color-primary-light);color:var(--color-primary);padding:1px 7px;border-radius:4px;font-weight:600;flex:none;white-space:nowrap}
.atk-ticket .tmain .sub .tag-mini.ok{background:rgba(52,199,89,.12);color:var(--color-success)}
.atk-ticket .stag{font-size:12px;font-weight:700;padding:4px 11px;border-radius:20px;display:inline-flex;align-items:center;gap:6px;background:color-mix(in srgb,var(--s) 12%,#fff);color:var(--s);width:fit-content}
.atk-ticket .stag .d{width:6px;height:6px;border-radius:50%;background:var(--s)}
.atk-ticket .trow.s-analysis .stag .d,.atk-ticket .trow.s-confirm .stag .d{animation:atk-pulse 1.6s infinite}
@keyframes atk-pulse{0%,100%{box-shadow:0 0 0 0 color-mix(in srgb,var(--s) 50%,transparent)}50%{box-shadow:0 0 0 5px transparent}}
.atk-ticket .vmini{display:flex;gap:3px;margin-top:6px}
.atk-ticket .vmini i{width:14px;height:4px;border-radius:3px;background:var(--color-gray-light)}
.atk-ticket .vmini i.pass{background:var(--color-verify)}
.atk-ticket .owner{display:flex;align-items:center;gap:8px;font-size:13px;color:#3a3a3c}
.atk-ticket .owner .av{width:24px;height:24px;border-radius:50%;display:grid;place-items:center;color:#fff;font-size:11px;font-weight:700;flex:none}
.atk-ticket .owner.me .av{outline:2px solid var(--color-primary);outline-offset:1px}
.atk-ticket .owner .me-tag{font-size:10px;color:var(--color-primary);font-weight:700}
.atk-ticket .grp{display:inline-block;max-width:100%;box-sizing:border-box;font-family:var(--font-mono);font-size:12px;color:#48484a;background:var(--color-off-white);padding:3px 9px;border-radius:5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle}
.atk-ticket .tm{font-size:13px;color:#48484a}
.atk-ticket .tm small{display:block;color:var(--color-gray);font-size:11px;font-family:var(--font-mono);margin-top:2px}
.atk-ticket .rowact{display:flex;justify-content:flex-end;gap:6px}
.atk-ticket .iconbtn{width:30px;height:30px;border-radius:8px;border:1px solid var(--color-gray-light);background:#fff;cursor:pointer;display:grid;place-items:center;font-size:14px;transition:all .15s;color:#48484a}
.atk-ticket .iconbtn:hover{border-color:var(--color-primary);color:var(--color-primary);background:var(--color-primary-light)}
.atk-ticket .iconbtn.del{color:var(--color-error);border-color:rgba(255,59,48,.35)}
.atk-ticket .iconbtn.del:hover{border-color:var(--color-error);color:#fff;background:var(--color-error)}
.atk-ticket .iconbtn:disabled{opacity:.4;cursor:not-allowed}
.atk-ticket .iconbtn.del:disabled:hover{background:#fff;color:var(--color-error);border-color:var(--color-gray-light)}
.atk-ticket .empty{padding:60px 20px;text-align:center;color:var(--color-gray);font-size:14px}

/* 分页 */
.atk-ticket .pager{display:flex;align-items:center;justify-content:space-between;padding:8px 4px;margin-top:6px}
.atk-ticket .pager .info{color:var(--color-gray);font-size:13px}
.atk-ticket .pager .pages{display:flex;gap:5px}
.atk-ticket .pager .pages button{min-width:32px;height:32px;border:1px solid var(--color-gray-light);background:#fff;border-radius:7px;cursor:pointer;font-family:inherit;font-size:13px;color:#48484a}
.atk-ticket .pager .pages button.on{background:var(--color-primary);border-color:var(--color-primary);color:#fff;font-weight:700}
.atk-ticket .pager .pages button:disabled{opacity:.4;cursor:not-allowed}

/* 抽屉 */
.atk-ticket-scrim{position:fixed;inset:0;background:rgba(29,29,31,.35);backdrop-filter:blur(2px);opacity:0;pointer-events:none;transition:opacity .25s;z-index:1040}
.atk-ticket-scrim.on{opacity:1;pointer-events:auto}
.atk-ticket-drawer{position:fixed;top:0;right:0;bottom:0;width:720px;max-width:94vw;background:#fff;box-shadow:var(--shadow-xl);transform:translateX(100%);transition:transform .3s cubic-bezier(.2,.8,.2,1);z-index:1041;display:flex;flex-direction:column;font-family:var(--font-sans);color:var(--color-black)}
.atk-ticket-drawer.on{transform:none}
.atk-ticket-drawer .s-analysis{--s:var(--color-info)}
.atk-ticket-drawer .s-confirm{--s:var(--color-warning)}
.atk-ticket-drawer .s-verify{--s:var(--color-verify)}
.atk-ticket-drawer .s-closed{--s:var(--color-success)}
.atk-ticket-drawer .s-failed{--s:var(--color-error)}
.atk-ticket-drawer .dh{padding:var(--space-xl) var(--space-xl) 0;flex:none}
.atk-ticket-drawer .dh .top{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.atk-ticket-drawer .dh .crumb{font-family:var(--font-mono);font-size:var(--text-xs);color:var(--color-gray);margin-bottom:8px}
.atk-ticket-drawer .dh h2{font-size:var(--text-lg);font-weight:700;line-height:1.4;display:flex;gap:9px;align-items:flex-start;margin:0}
.atk-ticket-drawer .dh .x{border:none;background:var(--color-off-white);width:32px;height:32px;border-radius:9px;cursor:pointer;font-size:16px;color:var(--color-gray);flex:none}
.atk-ticket-drawer .dh .x:hover{background:var(--color-gray-light)}
.atk-ticket-drawer .dh .btn-del{border:1px solid var(--color-error);background:#fff;color:var(--color-error);height:30px;padding:0 12px;border-radius:8px;cursor:pointer;font-size:var(--text-sm);font-weight:500}
.atk-ticket-drawer .dh .btn-del:hover{background:var(--color-error);color:#fff}
.atk-ticket-drawer .dh .btn-del:disabled{opacity:.5;cursor:not-allowed}
.atk-ticket-drawer .prio{font-size:11px;font-weight:800;font-family:var(--font-mono);padding:3px 9px;border-radius:5px;letter-spacing:.3px;width:fit-content}
.atk-ticket-drawer .prio.p0{background:rgba(255,59,48,.12);color:var(--color-error)}
.atk-ticket-drawer .prio.p1{background:rgba(255,149,0,.14);color:var(--color-warning)}
.atk-ticket-drawer .prio.p2{background:rgba(0,122,255,.12);color:var(--color-info)}
.atk-ticket-drawer .prio.p3{background:var(--color-off-white);color:var(--color-gray)}
.atk-ticket-drawer .dmeta{display:flex;flex-wrap:wrap;gap:18px;margin:14px 0 2px;font-size:13px}
.atk-ticket-drawer .dmeta div{color:var(--color-gray)}
.atk-ticket-drawer .dmeta b{color:var(--color-black);font-weight:600;margin-left:5px}
.atk-ticket-drawer .dmeta .mono{font-family:var(--font-mono);font-size:12px}

.atk-ticket-drawer .pipeline{display:flex;align-items:center;margin:10px 0 2px;padding:8px 14px;background:linear-gradient(180deg,#fff,var(--color-sidebar));border:1px solid var(--color-gray-light);border-radius:var(--radius-md)}
.atk-ticket-drawer .step{flex:1;display:flex;flex-direction:column;align-items:center;gap:4px;position:relative}
.atk-ticket-drawer .step .knob{width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:11px;background:#fff;border:2px solid var(--color-gray-light);color:var(--color-gray);z-index:2;transition:all .3s}
.atk-ticket-drawer .step .cap{font-size:11px;color:var(--color-gray);font-weight:600;white-space:nowrap;text-align:center;line-height:1.2}
.atk-ticket-drawer .step .cap small{display:block;font-weight:400;font-family:var(--font-mono);opacity:.7;font-size:10px;margin-top:0}
.atk-ticket-drawer .connector{position:absolute;top:12px;left:50%;width:100%;height:3px;background:var(--color-gray-light);z-index:1}
.atk-ticket-drawer .connector i{display:block;height:100%;width:0;background:var(--clr,var(--color-success));transition:width .6s}
.atk-ticket-drawer .step.done .knob{background:var(--sc);border-color:var(--sc);color:#fff}
.atk-ticket-drawer .step.done .cap{color:var(--color-black)}
.atk-ticket-drawer .step.cur .knob{border-color:var(--sc);color:var(--sc);box-shadow:0 0 0 5px color-mix(in srgb,var(--sc) 18%,transparent);animation:atk-pulse2 1.8s infinite}
@keyframes atk-pulse2{0%,100%{box-shadow:0 0 0 5px color-mix(in srgb,var(--sc) 18%,transparent)}50%{box-shadow:0 0 0 9px transparent}}
.atk-ticket-drawer .step.cur .cap{color:var(--sc)}

.atk-ticket-drawer .actzone{margin:14px var(--space-xl) 0;flex:none;border:1px solid var(--color-gray-light);border-radius:var(--radius-md);overflow:hidden}
.atk-ticket-drawer .actzone .az-head{display:flex;align-items:center;gap:9px;padding:11px 16px;background:linear-gradient(180deg,color-mix(in srgb,var(--color-warning) 7%,#fff),#fff);border-bottom:1px solid var(--color-gray-light)}
.atk-ticket-drawer .actzone.verify .az-head{background:linear-gradient(180deg,color-mix(in srgb,var(--color-verify) 7%,#fff),#fff)}
.atk-ticket-drawer .actzone.closed .az-head{background:linear-gradient(180deg,color-mix(in srgb,var(--color-success) 7%,#fff),#fff)}
.atk-ticket-drawer .actzone .az-head .ic{display:flex}
.atk-ticket-drawer .actzone .az-head .ttl{font-size:var(--text-sm);font-weight:700}
.atk-ticket-drawer .actzone .az-head .hint{font-size:12px;color:var(--color-gray);margin-left:auto}
.atk-ticket-drawer .actzone .az-body{padding:14px 16px}
.atk-ticket-drawer .actzone textarea{width:100%;border:1px solid var(--color-gray-light);border-radius:var(--radius-sm);padding:9px 12px;font-family:inherit;font-size:13px;resize:vertical;min-height:52px;outline:none;margin-bottom:11px;transition:border .15s}
.atk-ticket-drawer .actzone textarea:focus{border-color:var(--color-primary)}
.atk-ticket-drawer .actbtns{display:flex;gap:9px;flex-wrap:wrap}
.atk-ticket-drawer .btn{border:none;cursor:pointer;font-family:inherit;font-size:var(--text-sm);border-radius:var(--radius-sm);padding:9px 16px;font-weight:600;display:inline-flex;align-items:center;gap:7px;transition:all .16s;white-space:nowrap}
.atk-ticket-drawer .btn-primary{background:var(--color-primary);color:#fff;box-shadow:0 4px 12px rgba(108,92,231,.28)}
.atk-ticket-drawer .btn-primary:hover{background:var(--color-primary-hover);transform:translateY(-1px)}
.atk-ticket-drawer .btn-line{background:#fff;border:1px solid var(--color-gray-light);color:var(--color-black)}
.atk-ticket-drawer .btn-line:hover{border-color:var(--color-primary);color:var(--color-primary)}
.atk-ticket-drawer .btn-danger-ghost{background:rgba(255,59,48,.07);color:var(--color-error)}
.atk-ticket-drawer .btn-danger-ghost:hover{background:rgba(255,59,48,.13)}
.atk-ticket-drawer .btn[disabled]{opacity:.5;cursor:not-allowed;transform:none}
.atk-ticket-drawer .az-verify{display:grid;grid-template-columns:1fr 248px;gap:16px;align-items:center}
.atk-ticket-drawer .verify-card{background:linear-gradient(180deg,color-mix(in srgb,var(--color-verify) 7%,#fff),#fff);border:1px solid color-mix(in srgb,var(--color-verify) 30%,var(--color-gray-light));border-radius:var(--radius-md);padding:14px 16px}
.atk-ticket-drawer .verify-card .lab{font-size:12px;color:var(--color-gray);font-weight:600}
.atk-ticket-drawer .verify-card .big{font-size:22px;font-weight:800;color:var(--color-verify);font-variant-numeric:tabular-nums;margin:3px 0 10px}
.atk-ticket-drawer .vbar{height:8px;border-radius:20px;display:flex;gap:3px}
.atk-ticket-drawer .vbar i{flex:1;background:var(--color-gray-light);border-radius:20px;transition:background .4s}
.atk-ticket-drawer .vbar i.pass{background:var(--color-verify)}
.atk-ticket-drawer .vmeta2{display:flex;justify-content:space-between;margin-top:9px;font-size:12px;color:var(--color-gray)}
.atk-ticket-drawer .vmeta2 b{color:var(--color-black)}

.atk-ticket-drawer .tabs{display:flex;gap:22px;margin:16px var(--space-xl) 0;border-bottom:1px solid var(--color-gray-light);flex:none}
.atk-ticket-drawer .tabs button{border:none;background:none;cursor:pointer;font-family:inherit;font-size:var(--text-sm);font-weight:600;color:var(--color-gray);padding:11px 0;position:relative}
.atk-ticket-drawer .tabs button.on{color:var(--color-primary)}
.atk-ticket-drawer .tabs button.on::after{content:"";position:absolute;left:0;right:0;bottom:-1px;height:2.5px;background:var(--color-primary);border-radius:3px}
.atk-ticket-drawer .dbody{flex:1;overflow-y:auto;padding:var(--space-xl)}
.atk-ticket-drawer .pane{animation:atk-fade .3s}
@keyframes atk-fade{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}

/* 报告 */
.atk-report{position:relative;background:var(--color-off-white);border-radius:var(--radius-md);padding:48px 24px 22px}
.atk-report .fs-btn{position:absolute;top:14px;right:14px;display:flex;align-items:center;gap:6px;border:1px solid var(--color-gray-light);background:#fff;border-radius:var(--radius-sm);padding:5px 11px;font-family:inherit;font-size:12px;font-weight:600;color:#48484a;cursor:pointer;transition:all .15s;z-index:2}
.atk-report .fs-btn:hover{border-color:var(--color-primary);color:var(--color-primary);box-shadow:var(--shadow-sm)}
.atk-report .md h1,.atk-report .md h2,.atk-report .md h3{font-size:var(--text-base);margin:18px 0 6px;display:flex;align-items:center;gap:8px;font-weight:700}
.atk-report .md h1::before,.atk-report .md h2::before,.atk-report .md h3::before{content:"";width:4px;height:16px;background:var(--color-primary);border-radius:3px;flex:none}
.atk-report .md h4{font-size:var(--text-sm);margin:16px 0 6px}
.atk-report .md p{color:#3a3a3c;line-height:1.75;font-size:var(--text-sm);margin:10px 0}
.atk-report .md ul{margin:6px 0 6px 18px;color:#3a3a3c;line-height:1.8;font-size:var(--text-sm)}
.atk-report .md ol{margin:6px 0 6px 20px;color:#3a3a3c;line-height:1.85;font-size:var(--text-sm)}
.atk-report .md code{font-family:var(--font-mono);background:#fff;border:1px solid var(--color-gray-light);padding:1px 6px;border-radius:4px;font-size:12px;color:var(--color-primary-hover)}
.atk-report .md pre{background:#1e1e2e;color:#d4d4e8;font-family:var(--font-mono);font-size:12px;padding:13px 15px;border-radius:8px;margin:10px 0;line-height:1.6;overflow-x:auto}
.atk-report .md pre code{background:none;border:none;color:inherit;padding:0}
.atk-report .md blockquote{margin:12px 0;padding:10px 16px;border-left:3px solid var(--color-primary);background:var(--color-primary-light);border-radius:0 var(--radius-sm) var(--radius-sm) 0;color:#48484a;font-size:13px;line-height:1.7}
.atk-report .md table{width:100%;border-collapse:collapse;margin:12px 0;font-size:13px;background:#fff;border-radius:var(--radius-sm);overflow:hidden;box-shadow:var(--shadow-sm)}
.atk-report .md th{background:var(--color-primary-light);color:var(--color-primary-hover);text-align:left;padding:9px 12px;font-weight:700;font-size:12px}
.atk-report .md td{padding:9px 12px;border-top:1px solid var(--color-gray-light);color:#3a3a3c}
.atk-report .md hr{border:none;border-top:1px solid var(--color-gray-light);margin:22px 0}
.atk-report .meta-foot{color:var(--color-gray);font-size:12px;margin-top:18px;border-top:1px solid var(--color-gray-light);padding-top:14px}

/* 分析报告版本切换条 */
.atk-versions{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.atk-versions .lbl{font-size:12px;color:var(--color-gray);font-weight:600}
.atk-versions .vpills{display:flex;gap:6px;flex-wrap:wrap}
.atk-versions .vp{border:1px solid var(--color-gray-light);background:#fff;border-radius:20px;padding:4px 12px;font-size:12px;font-weight:600;color:#48484a;cursor:pointer;display:inline-flex;align-items:center;gap:5px;transition:all .15s}
.atk-versions .vp:hover{border-color:var(--color-primary);color:var(--color-primary)}
.atk-versions .vp.on{background:var(--color-primary);border-color:var(--color-primary);color:#fff}
.atk-versions .vp .star{color:var(--color-verify);font-size:13px;line-height:1}
.atk-versions .vp.on .star{color:#fff}
.atk-versions .veff-cta{margin-left:auto;border:1px solid var(--color-verify);background:#fff;color:var(--color-verify);border-radius:var(--radius-sm);padding:5px 12px;font-size:12px;font-weight:600;cursor:pointer;transition:all .15s}
.atk-versions .veff-cta:hover{background:var(--color-verify);color:#fff}
.atk-versions .veff-cta:disabled{cursor:not-allowed;opacity:.5}
.atk-versions .veff-tag{margin-left:auto;font-size:11px;color:var(--color-verify);background:color-mix(in srgb,var(--color-verify) 12%,#fff);border:1px solid color-mix(in srgb,var(--color-verify) 35%,transparent);border-radius:20px;padding:3px 10px;font-weight:600}

/* 「验证结果」面板：按分析版本分组 + 每轮可展开完整报告 */
.atk-verify-panel{padding:4px 0}
.atk-verify-panel .vg{border:1px solid var(--color-gray-light);border-radius:var(--radius-md);background:#fff;margin-bottom:10px;overflow:hidden}
.atk-verify-panel .vg.eff{border-color:color-mix(in srgb,var(--color-verify) 38%,var(--color-gray-light))}
.atk-verify-panel .vg-head{display:flex;align-items:center;gap:10px;padding:10px 14px;cursor:pointer;background:linear-gradient(180deg,#fff,var(--color-sidebar));border-bottom:1px solid var(--color-gray-light)}
.atk-verify-panel .vg.folded .vg-head{border-bottom:none}
.atk-verify-panel .vg-head:hover{background:var(--color-off-white)}
.atk-verify-panel .vg-head .vg-ver{font-family:var(--font-mono);font-weight:800;font-size:12px;color:#fff;background:var(--color-primary);border-radius:10px;padding:2px 10px;flex:none}
.atk-verify-panel .vg.eff .vg-head .vg-ver{background:var(--color-verify)}
.atk-verify-panel .vg-head .vg-eff{font-size:11px;font-weight:600;color:var(--color-verify);background:color-mix(in srgb,var(--color-verify) 12%,#fff);border:1px solid color-mix(in srgb,var(--color-verify) 30%,transparent);border-radius:10px;padding:1px 9px;flex:none}
.atk-verify-panel .vg-head .vg-meta{flex:1;font-size:12px;color:var(--color-gray);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.atk-verify-panel .vg-head .vg-toggle{font-size:14px;color:var(--color-gray);flex:none}
.atk-verify-panel .vg-body{padding:10px 14px}
.atk-verify-panel .vr-empty{color:var(--color-gray);font-size:12px;padding:6px 0}
.atk-verify-panel .vr-tabs{display:flex;gap:6px;flex-wrap:wrap;padding:2px 0 10px}
.atk-verify-panel .vr-tab{display:inline-flex;align-items:center;gap:8px;padding:5px 12px;border:1px solid var(--color-gray-light);background:#fff;border-radius:999px;font-family:inherit;font-size:12px;cursor:pointer;transition:all .15s;color:#48484a}
.atk-verify-panel .vr-tab:hover{border-color:var(--color-primary);color:var(--color-primary)}
.atk-verify-panel .vr-tab.on{border-color:var(--color-primary);background:var(--color-primary-light);color:var(--color-primary-hover);font-weight:600}
.atk-verify-panel .vr-tab.pass.on{border-color:var(--color-verify);background:rgba(0,180,166,.1);color:var(--color-verify)}
.atk-verify-panel .vr-tab.fail.on{border-color:var(--color-error);background:rgba(255,59,48,.08);color:var(--color-error)}
.atk-verify-panel .vr-tab .vno{font-family:var(--font-mono);font-weight:700}
.atk-verify-panel .vr-tab .vtime{font-family:var(--font-mono);color:var(--color-gray);font-size:11px}
.atk-verify-panel .vr-tab.on .vtime{color:inherit;opacity:.75}
.atk-verify-panel .vr-tab .vresult{font-size:10px;font-weight:700;padding:1px 7px;border-radius:10px;text-transform:uppercase}
.atk-verify-panel .vr-tab .vresult.pass{background:rgba(0,180,166,.12);color:var(--color-verify)}
.atk-verify-panel .vr-tab .vresult.fail{background:rgba(255,59,48,.12);color:var(--color-error)}
.atk-verify-panel .vr-tab .vresult.undecidable{background:var(--color-off-white);color:var(--color-gray)}
.atk-verify-panel .vr-body{padding:0;background:transparent}

/* 全屏阅读层 */
.atk-fsmask{position:fixed;inset:0;background:rgba(29,29,31,.55);backdrop-filter:blur(4px);z-index:1060;animation:atk-fade .2s}
.atk-fsview{position:fixed;top:3vh;left:50%;transform:translateX(-50%);width:min(900px,92vw);height:94vh;background:#fff;border-radius:var(--radius-lg);box-shadow:var(--shadow-xl);display:flex;flex-direction:column;overflow:hidden;animation:atk-pop .26s cubic-bezier(.2,.8,.3,1.2)}
@keyframes atk-pop{from{opacity:0;transform:translateX(-50%) scale(.94)}to{opacity:1;transform:translateX(-50%) scale(1)}}
.atk-fsview .fs-top{display:flex;align-items:center;gap:12px;padding:18px 26px;border-bottom:1px solid var(--color-gray-light);flex:none}
.atk-fsview .fs-top .pj{font-family:var(--font-mono);font-size:12px;color:var(--color-gray)}
.atk-fsview .fs-top h2{font-size:var(--text-base);font-weight:700;line-height:1.4;flex:1;margin:0;display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical;overflow:hidden}
.atk-fsview .fs-top .x{border:none;background:var(--color-off-white);width:32px;height:32px;border-radius:9px;cursor:pointer;font-size:16px;color:var(--color-gray);flex:none}
.atk-fsview .fs-top .x:hover{background:var(--color-gray-light)}
.atk-fsview .fs-top .fs-actions{display:flex;align-items:center;gap:18px;flex:none}
.atk-fsview .fs-scroll{flex:1;overflow-y:auto;padding:32px 48px 56px}
.atk-fsview .atk-report{background:none;padding:0;max-width:760px;margin:0 auto}
.atk-fsview .atk-report .fs-btn{display:none}

/* 时间线 */
.atk-ticket-drawer .timeline{position:relative;padding-left:26px}
.atk-ticket-drawer .timeline::before{content:"";position:absolute;left:8px;top:6px;bottom:6px;width:2px;background:var(--color-gray-light)}
.atk-ticket-drawer .tl{position:relative;padding-bottom:20px}
.atk-ticket-drawer .tl .knob{position:absolute;left:-25px;top:1px;width:18px;height:18px;border-radius:50%;display:grid;place-items:center;background:#fff;border:2px solid var(--ec,var(--color-gray-light));z-index:2}
.atk-ticket-drawer .tl .knob i{width:7px;height:7px;border-radius:50%;background:var(--ec,var(--color-gray))}
.atk-ticket-drawer .tl .when{font-size:12px;color:var(--color-gray);font-family:var(--font-mono)}
.atk-ticket-drawer .tl .what{font-size:var(--text-sm);margin-top:3px;line-height:1.5}
.atk-ticket-drawer .tl .who{font-size:12px;color:var(--color-gray);margin-top:2px}
.atk-ticket-drawer .tl .pill{display:inline-block;font-size:10px;font-weight:700;padding:1px 8px;border-radius:20px;margin-right:6px;font-family:var(--font-mono)}
/* 报告反馈按钮在版本切换条上的占位（VerifyResultPanel 中走内联样式，避免热更新 <style> 缓存） */
.atk-ticket-drawer .atk-versions .vfb-slot{display:inline-flex;align-items:center}
/* ant message/notification 默认 z-index 1010，会被抽屉蒙层（1040+）盖住，抬到最顶层 */
.ant-message,.ant-notification{z-index:1100 !important}

/* 建单弹窗 */
.atk-mask{position:fixed;inset:0;background:rgba(29,29,31,.4);backdrop-filter:blur(3px);display:grid;place-items:center;z-index:1050;animation:atk-fade .2s}
.atk-modal{width:560px;max-height:86vh;overflow-y:auto;background:#fff;border-radius:var(--radius-lg);box-shadow:var(--shadow-xl);animation:atk-pop-c .26s cubic-bezier(.2,.8,.3,1.2);font-family:var(--font-sans);color:var(--color-black)}
@keyframes atk-pop-c{from{opacity:0;transform:scale(.94) translateY(10px)}to{opacity:1;transform:none}}
.atk-modal header{padding:20px 26px 15px;border-bottom:1px solid var(--color-gray-light);display:flex;align-items:center;justify-content:space-between}
.atk-modal header h3{font-size:var(--text-lg);margin:0}
.atk-modal header .x{cursor:pointer;color:var(--color-gray);font-size:20px;border:none;background:none}
.atk-modal .form{padding:20px 26px}
.atk-modal .fg{margin-bottom:14px}
.atk-modal .fg label{display:block;font-size:13px;font-weight:600;margin-bottom:6px;color:#1d1d1f;letter-spacing:0}
.atk-modal .fg label .req{color:var(--color-error);font-weight:600;margin-left:2px}
.atk-modal .fg > input,.atk-modal .fg > textarea,.atk-modal .fg > select{width:100%;border:1px solid #ececf1;background:#fff;border-radius:8px;padding:9px 12px;font-family:inherit;font-size:13.5px;outline:none;color:var(--color-black);transition:all .15s}
.atk-modal .fg > input::placeholder,.atk-modal .fg > textarea::placeholder{color:#b8b8c0}
.atk-modal .fg > input:hover,.atk-modal .fg > textarea:hover{border-color:#dcdce4}
.atk-modal .fg > input:focus,.atk-modal .fg > textarea:focus,.atk-modal .fg > select:focus{border-color:var(--color-primary);background:#fff;box-shadow:0 0 0 3px color-mix(in srgb,var(--color-primary) 12%,transparent)}
.atk-modal .fg > textarea{resize:vertical;min-height:84px;line-height:1.6}
.atk-modal .prio-pick{display:flex;gap:6px}
.atk-modal .prio-pick button{flex:1;border:1px solid #ececf1;background:#fff;border-radius:7px;padding:7px 10px;cursor:pointer;font-family:var(--font-mono);font-weight:700;font-size:13px;color:#8a8a8e;transition:all .15s;outline:none;letter-spacing:.5px}
.atk-modal .prio-pick button:hover{border-color:#dcdce4;color:#48484a}
.atk-modal .prio-pick button.on{background:#fff}
.atk-modal .prio-pick button.on.p0{border-color:var(--color-error);background:rgba(255,59,48,.08);color:var(--color-error);box-shadow:0 0 0 3px rgba(255,59,48,.08)}
.atk-modal .prio-pick button.on.p1{border-color:var(--color-warning);background:rgba(255,149,0,.08);color:var(--color-warning);box-shadow:0 0 0 3px rgba(255,149,0,.08)}
.atk-modal .prio-pick button.on.p2{border-color:var(--color-info);background:rgba(0,122,255,.08);color:var(--color-info);box-shadow:0 0 0 3px rgba(0,122,255,.08)}
.atk-modal .prio-pick button.on.p3{border-color:var(--color-primary);background:var(--color-primary-light);color:var(--color-primary);box-shadow:0 0 0 3px color-mix(in srgb,var(--color-primary) 10%,transparent)}
.atk-modal footer{padding:14px 24px;border-top:1px solid #ececf1;display:flex;justify-content:flex-end;gap:10px;background:#fff}
.atk-modal .btn{border:none;cursor:pointer;font-family:inherit;font-size:13px;border-radius:8px;padding:8px 18px;font-weight:500;display:inline-flex;align-items:center;gap:7px;transition:all .15s}
.atk-modal .btn-primary{background:var(--color-primary);color:#fff;box-shadow:0 2px 8px rgba(108,92,231,.25)}
.atk-modal .btn-primary:hover:not(:disabled){background:var(--color-primary-hover);box-shadow:0 4px 12px rgba(108,92,231,.3)}
.atk-modal .btn-primary:disabled{opacity:.45;cursor:not-allowed;box-shadow:none}
.atk-modal .btn-ghost{background:transparent;color:#48484a;border:1px solid #ececf1}
.atk-modal .btn-ghost:hover{background:#fafbfc;border-color:#dcdce4}
.atk-modal.as-drawer{position:fixed;inset:0 0 0 auto;left:auto;width:720px;max-width:94vw;max-height:none;height:100%;border-radius:0;overflow:hidden;display:flex;flex-direction:column;transform:translateX(100%);transition:transform .3s cubic-bezier(.2,.8,.2,1);animation:none;z-index:1045;background:#f7f8fa;-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;text-rendering:optimizeLegibility}
.atk-modal.as-drawer.on{transform:none}
.atk-modal.as-drawer .form{flex:1;overflow-y:auto;padding:16px 20px 20px;background:transparent}
.atk-modal.as-drawer footer{flex:none;background:#fff;border-top:1px solid #ececf1;box-shadow:none;padding:12px 20px}
.atk-modal.as-drawer .atk-create-hd{padding:12px 20px;display:flex;align-items:center;justify-content:space-between;gap:12px;background:#fff;border-bottom:1px solid #ececf1}
.atk-modal.as-drawer .atk-create-hd h3{font-size:var(--text-base);font-weight:600;margin:0;color:var(--color-black);line-height:1.4}
.atk-modal.as-drawer .atk-create-hd .x{border:none;background:var(--color-off-white);width:28px;height:28px;border-radius:8px;cursor:pointer;font-size:14px;color:var(--color-gray);flex:none;display:grid;place-items:center}
.atk-modal.as-drawer .atk-create-hd .x:hover{background:var(--color-gray-light)}

.atk-modal .fsec{background:#fff;border-radius:10px;margin-bottom:18px;position:relative;padding:14px 16px}
.atk-modal .fsec:last-child{margin-bottom:0}
.atk-modal .fsec-hd{display:flex;align-items:center;gap:8px;margin-bottom:12px;position:relative}
.atk-modal .fsec-hd::before{content:"";width:3px;height:13px;border-radius:2px;background:var(--color-primary);flex:none}
.atk-modal .fsec.accent-primary .fsec-hd::before{background:var(--color-primary)}
.atk-modal .fsec.accent-analysis .fsec-hd::before{background:var(--color-info)}
.atk-modal .fsec.accent-verify .fsec-hd::before{background:var(--color-verify)}
.atk-modal .fsec.accent-notify .fsec-hd::before{background:var(--color-warning)}
.atk-modal .fsec-hd h4{font-size:13px;font-weight:700;color:#1d1d1f;margin:0;letter-spacing:0}
.atk-modal .fsec-hd .hint{font-size:12px;color:#8a8a8e;font-weight:400}
.atk-modal .fsec-bd{padding:0}
.atk-modal .fsec-bd .fg:last-child{margin-bottom:0}

.atk-modal .vplan{display:flex;gap:10px}
.atk-modal .vplan .vp-cell{flex:1;min-width:0}
.atk-modal .vplan .vp-cap{font-size:12px;color:#48484a;margin-bottom:6px;font-weight:500}
.atk-modal .ott-head{display:flex !important;align-items:center;gap:12px;margin-bottom:4px;flex-wrap:nowrap}
.atk-modal .ott-head > label{display:inline-block;margin-bottom:0;flex:none;width:auto}
.atk-modal .ott-head > .seg{flex:none}
.atk-modal .ott-picker{padding-left:0}
.atk-modal .seg{display:inline-flex;gap:0;flex:none}
.atk-modal .seg button{border:none;background:transparent;font-size:12px;color:var(--color-gray);padding:4px 10px;cursor:pointer;font-family:inherit;transition:color .15s;border-bottom:2px solid transparent;outline:none;-webkit-appearance:none;appearance:none}
.atk-modal .seg button:focus,.atk-modal .seg button:focus-visible{outline:none;box-shadow:none}
.atk-modal .seg button:hover{color:var(--color-black)}
.atk-modal .seg button.on{color:var(--color-primary);font-weight:600;border-bottom-color:var(--color-primary)}
.atk-modal .field-hint{font-size:11.5px;color:var(--color-gray);margin-top:5px;line-height:1.4}
`;
