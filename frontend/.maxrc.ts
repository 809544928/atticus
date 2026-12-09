import { defineConfig } from '@yqg/max';

export default defineConfig({
  title: "Atticus",
  routes: [
    {
      path: '/',
      name: 'chat',
      component: '@/pages/console',
      meta: {
        title: '对话',
        hideInMenu: true,
        icon: 'SmileOutlined',
      },
    },
    {
      path: '/config',
      name: 'config',
      component: '@/pages/config',
      meta: {
        title: 'agent广场',
        icon: 'RocketOutlined',
      },
    },
    {
      path: '/config/create',
      name: 'configCreate',
      component: '@/pages/config/edit',
      meta: {
        title: '新建 Agent',
        hidden: true,
      },
    },
    {
      path: '/config/edit/:id',
      name: 'configEdit',
      component: '@/pages/config/edit',
      meta: {
        title: '编辑 Agent',
        hidden: true,
      },
    },
    {
      path: '/alert-analysis',
      name: 'alertAnalysis',
      component: '@/pages/alert-analysis',
      meta: {
        title: '告警分析',
        icon: 'AlertOutlined',
      },
    },
    {
      path: '/inspection',
      name: 'inspection',
      component: '@/pages/inspection',
      meta: {
        title: '自动巡检',
        icon: 'ScheduleOutlined',
      },
    },
    {
      path: '/inspection/history',
      name: 'inspectionHistory',
      component: '@/pages/inspection/history',
      meta: {
        title: '巡检历史',
        hidden: true,
      },
    },
    {
      path: '/inspection/tasks/:id',
      name: 'inspectionTaskDetail',
      component: '@/pages/inspection/detail',
      meta: {
        title: '巡检任务详情',
        hidden: true,
      },
    },
    {
      path: '/inspection/quick-adopt',
      name: 'inspectionQuickAdopt',
      component: '@/pages/inspection/quick-adopt',
      meta: {
        title: '一键采纳',
        hidden: true,
      },
    },
    {
      path: '/ticket',
      name: 'ticket',
      component: '@/pages/ticket',
      meta: {
        title: '工单管理',
        icon: 'FileTextOutlined',
      },
    },
    {
      path: '/sop-harness',
      name: 'sopHarness',
      component: '@/pages/sop-harness',
      meta: {
        title: 'SOP Harness',
        icon: 'ToolOutlined',
      },
    },
    {
      path: '/dashboard',
      name: 'dashboard',
      component: '@/pages/dashboard',
      meta: {
        title: '监控统计',
        icon: 'DashboardOutlined',
      },
    },
    {
      path: '/risk-control',
      name: 'riskControl',
      component: '@/pages/risk-control',
      meta: {
        title: '管控操作台',
        icon: 'SafetyCertificateOutlined',
      },
    },
    {
      path: '/experiment',
      name: 'experiment',
      component: '@/pages/eval/layout',
      meta: {
        title: '评测中心',
        icon: 'ExperimentOutlined',
      },
      children: [
        {
          path: '',
          name: 'experimentList',
          component: '@/pages/eval/index',
          meta: {
            title: '实验列表',
          },
        },
        {
          path: 'reviews',
          name: 'myReviews',
          component: '@/pages/eval/reviews',
          meta: {
            title: '审核',
          },
        },
      ],
    },
    {
      path: '/experiment/create',
      name: 'experimentCreate',
      component: '@/pages/eval/create-page',
      meta: {
        title: '新建实验',
        hidden: true,
      },
    },
    {
      path: '/experiment/:id',
      name: 'experimentDetail',
      component: '@/pages/eval/detail',
      meta: {
        title: '实验详情',
        hidden: true,
      },
    },
    {
      path: '/experiment/:id/edit',
      name: 'experimentEdit',
      component: '@/pages/eval/edit-page',
      meta: {
        title: '编辑实验',
        hidden: true,
      },
    },
    {
      path: '/experiment/:id/runs',
      name: 'experimentRuns',
      component: '@/pages/eval/runs/list',
      meta: {
        title: '全部 Runs',
        hidden: true,
      },
    },
    {
      path: '/experiment/:id/runs/:runId',
      name: 'experimentRunDetail',
      component: '@/pages/eval/runs/detail',
      meta: {
        title: 'Run 详情',
        hidden: true,
      },
    },
    {
      path: '/share/:shareId',
      name: 'share',
      component: '@/pages/share',
      meta: {
        title: '分享的对话',
        hidden: true,
      },
    },
  ],
  maxDesign: {},
  pinia: {},
  layout: {
    title: "Atticus",
    logo: "/images/shocked-duck.gif",
    useHeaderOther: true,
    useChidori: true,
    defaultCollapsed: true,
    token:{
        colorPrimary: '#6C5CE7'
    },
  },
  tailwindcss: {},
  plugins: ['@yqg/max-layout-plugin', '@yqg/plugin-tailwindcss'],
  proxy: {
    '/chidori': {
      target: 'https://chidori-api-test.yangqianguan.com',
      changeOrigin: true,
      rewrite: (path) => path.replace(/^\/chidori/, ''),
    },
    '/atticus': {
      target: 'http://0.0.0.0:8000',
      changeOrigin: true,
    },
    '/lifesaver': {
      target: 'http://0.0.0.0:8110',
      changeOrigin: true,
    },
  }
});
