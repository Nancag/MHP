<script setup>
import { computed, ref } from 'vue'

const navActive = ref('pulls')
const filterText = ref('IS: PR 状态: 开放')
const searchText = ref('')
const filterOpen = ref(false)
const listLayout = ref('rows')
const selected = ref(false)
const toast = ref('')

const pullRequest = {
  number: 1,
  title: '强化授权、存储和后台任务限制',
  author: '78951236',
  updated: '2 分钟前开业',
}

const visiblePulls = computed(() => {
  const query = searchText.value.trim().toLowerCase()
  if (!query || pullRequest.title.toLowerCase().includes(query)) return [pullRequest]
  return []
})

function notify(message) {
  toast.value = message
  window.clearTimeout(notify.timer)
  notify.timer = window.setTimeout(() => { toast.value = '' }, 1800)
}

function chooseNav(key) {
  navActive.value = key
  if (key !== 'pulls') notify('此导航项已选中')
}

function createPull() {
  notify('新建拉取请求')
}
</script>

<template>
  <div class="github-shell">
    <header class="github-topbar">
      <button class="icon-button menu-button" type="button" aria-label="打开菜单" title="打开菜单" @click="notify('菜单')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
      </button>
      <button class="github-mark" type="button" aria-label="GitHub 首页" title="GitHub 首页" @click="notify('GitHub 首页')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 .7a11.3 11.3 0 0 0-3.58 22c.57.1.78-.25.78-.55v-2.15c-3.17.69-3.84-1.34-3.84-1.34-.52-1.32-1.27-1.67-1.27-1.67-1.04-.72.08-.71.08-.71 1.15.08 1.76 1.18 1.76 1.18 1.02 1.75 2.67 1.25 3.32.96.1-.74.4-1.25.73-1.54-2.53-.29-5.2-1.26-5.2-5.62 0-1.24.44-2.25 1.17-3.04-.12-.29-.51-1.44.11-3 0 0 .96-.31 3.12 1.16a10.8 10.8 0 0 1 5.68 0c2.17-1.47 3.12-1.16 3.12-1.16.62 1.56.23 2.71.11 3 .73.79 1.17 1.8 1.17 3.04 0 4.37-2.67 5.33-5.21 5.61.41.36.78 1.06.78 2.14v3.18c0 .31.2.66.79.55A11.3 11.3 0 0 0 12 .7Z" /></svg>
      </button>
      <button class="repo-crumb" type="button" @click="notify('仓库菜单')"><span>南卡</span><b>/</b><strong>MHP</strong><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg></button>

      <div class="topbar-actions">
        <label class="global-search">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></svg>
          <input aria-label="搜索类型或跳转" placeholder="搜索类型 /" />
        </label>
        <button class="profile-button" type="button" aria-label="账户菜单" title="账户菜单" @click="notify('账户菜单')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="8" cy="8" r="2.5" /><circle cx="16" cy="8" r="2.5" /><path d="M3.5 18c.7-2.6 2.2-4 4.5-4s3.8 1.4 4.5 4M11.5 18c.7-2.6 2.2-4 4.5-4s3.8 1.4 4.5 4" /></svg>
          <svg class="chevron" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg>
        </button>
        <span class="topbar-divider"></span>
        <button class="icon-button" type="button" aria-label="创建新内容" title="创建新内容" @click="createPull"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg><svg class="chevron" viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg></button>
        <button class="icon-button" type="button" aria-label="问题" title="问题" @click="notify('问题')"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M9.7 9.3a2.4 2.4 0 1 1 3.4 2.2c-.7.3-1.1.8-1.1 1.6v.5M12 17.4h.01" /></svg></button>
        <button class="icon-button" type="button" aria-label="分支" title="分支" @click="notify('分支')"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="5" r="2" /><circle cx="18" cy="19" r="2" /><circle cx="18" cy="5" r="2" /><path d="M6 7v5a7 7 0 0 0 7 7h3M6 7v1a7 7 0 0 1 7-7h3" /></svg></button>
        <button class="icon-button" type="button" aria-label="收件箱" title="收件箱" @click="notify('收件箱')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v14H4zM4 14h4l1.4 2h5.2l1.4-2h4" /></svg></button>
        <button class="icon-button" type="button" aria-label="归档" title="归档" @click="notify('归档')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16v4H4zM6 10v9h12v-9M9 14h6" /></svg></button>
        <button class="account-avatar" type="button" aria-label="用户头像" title="用户头像" @click="notify('用户头像')"><span>中</span></button>
      </div>
    </header>

    <nav class="github-mainnav" aria-label="仓库导航">
      <button v-for="item in [
        { key: 'code', label: '代码', icon: 'code' },
        { key: 'issues', label: '议题', icon: 'issue' },
        { key: 'pulls', label: '拉取请求', icon: 'pull', count: 1 },
        { key: 'people', label: '代理人', icon: 'cloud' },
        { key: 'actions', label: '行动', icon: 'play' },
        { key: 'projects', label: '项目', icon: 'grid' },
        { key: 'security', label: '安全性与质量', icon: 'shield' },
        { key: 'insights', label: '见解', icon: 'chart' },
        { key: 'settings', label: '背景设定', icon: 'gear' },
      ]" :key="item.key" class="mainnav-item" :class="{ active: navActive === item.key }" type="button" @click="chooseNav(item.key)">
        <svg v-if="item.icon === 'code'" viewBox="0 0 24 24" aria-hidden="true"><path d="m8 7-5 5 5 5M16 7l5 5-5 5M14 4l-4 16" /></svg>
        <svg v-else-if="item.icon === 'issue'" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16h.01" /></svg>
        <svg v-else-if="item.icon === 'pull'" viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="6" r="2" /><circle cx="18" cy="18" r="2" /><path d="M6 8v8a2 2 0 0 0 2 2h6M18 16V8a2 2 0 0 0-2-2h-2" /></svg>
        <svg v-else-if="item.icon === 'cloud'" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 18a4 4 0 0 1-.4-8A6 6 0 0 1 17 8a4 4 0 0 1 1 7.9H6Z" /></svg>
        <svg v-else-if="item.icon === 'play'" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m10 8 5 4-5 4z" /></svg>
        <svg v-else-if="item.icon === 'grid'" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="6" height="6" /><rect x="14" y="4" width="6" height="6" /><rect x="4" y="14" width="6" height="6" /><rect x="14" y="14" width="6" height="6" /></svg>
        <svg v-else-if="item.icon === 'shield'" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 19 6v5c0 4.4-2.7 8-7 10-4.3-2-7-5.6-7-10V6l7-3Z" /><path d="m9 12 2 2 4-4" /></svg>
        <svg v-else-if="item.icon === 'chart'" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19V5M4 19h17M8 16v-4M12 16V8M16 16v-6M20 16v-9" /></svg>
        <svg v-else viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3" /><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M18.4 5.6 17 7M7 17l-1.4 1.4" /></svg>
        <span>{{ item.label }}</span><em v-if="item.count">{{ item.count }}</em>
      </button>
    </nav>

    <div class="github-body">
      <aside class="github-sidebar">
        <button class="side-item active" type="button" @click="chooseNav('pulls')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 5v12M18 19V7M6 9h8a4 4 0 0 0 4-4M6 15h8a4 4 0 0 1 4 4" /></svg><span>拉取请求</span></button>
        <button class="side-item" type="button" @click="notify('作者：我')"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="9" r="3.2" /><path d="M5 20c.8-3.5 3.1-5.2 7-5.2s6.2 1.7 7 5.2" /></svg><span>作者：我</span></button>
        <button class="side-item" type="button" @click="notify('分配给我')"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="7" r="3" /><path d="M5 20c.7-3.4 3-5 7-5s6.3 1.6 7 5" /></svg><span>分配给我</span></button>
        <button class="side-item" type="button" @click="notify('牵扯到我')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h14v10H9l-4 4z" /></svg><span>牵扯到我</span></button>
        <button class="side-item" type="button" @click="notify('审查请求')"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="6" r="2" /><circle cx="18" cy="18" r="2" /><path d="M6 8v7a3 3 0 0 0 3 3h7M18 16V9a3 3 0 0 0-3-3H8" /></svg><span>审查请求</span></button>
        <div class="sidebar-rule"></div>
        <button class="side-item" type="button" @click="notify('里程碑')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19V5M5 6h11l-2 3 2 3H5M5 19h15" /></svg><span>里程碑</span></button>
        <button class="side-item" type="button" @click="notify('唱片公司')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 8 7-4 7 4-7 4-7-4Z" /><path d="M5 8v8l7 4 7-4V8M12 12v8" /></svg><span>唱片公司</span></button>
        <div class="sidebar-bottom">
          <button class="side-item" type="button" @click="notify('反馈')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h14v10H9l-4 4z" /></svg><span>反馈</span></button>
          <button class="side-item" type="button" @click="notify('折叠侧边栏')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v14H4zM9 5v14M6.5 12h.01" /></svg><span>折叠侧边栏</span></button>
        </div>
      </aside>

      <main class="github-content">
        <div class="content-heading"><h1>所有拉取请求</h1><button class="new-pull" type="button" @click="createPull">新的拉取请求</button></div>
        <div class="filter-bar">
          <button class="filter-input" type="button" @click="filterOpen = !filterOpen"><span>{{ filterText }}</span></button>
          <button class="clear-filter" type="button" aria-label="清除筛选" title="清除筛选" @click="filterText = ''"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 7 10 10M17 7 7 17" /></svg></button>
          <button class="filter-search" type="button" aria-label="搜索拉取请求" title="搜索拉取请求" @click="notify('已应用筛选')"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 4.5 4.5" /></svg></button>
          <div v-if="filterOpen" class="filter-popover"><button type="button" @click="filterText = 'IS: PR 状态: 开放'; filterOpen = false">开放的拉取请求</button><button type="button" @click="filterText = 'IS: PR 状态: 关闭'; filterOpen = false">已关闭的拉取请求</button></div>
        </div>
        <section class="pull-list">
          <header class="list-toolbar">
            <label class="select-all"><input v-model="selected" type="checkbox" aria-label="全选拉取请求" /><span></span></label>
            <button class="status-tab" type="button" @click="notify('显示开放的拉取请求')"><strong>开放</strong><em>1</em></button>
            <button class="closed-tab" type="button" @click="notify('显示已关闭的拉取请求')">关闭 <em>0</em></button>
            <div class="sort-controls">
              <button type="button" @click="notify('作者筛选')">作者 <svg viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></button>
              <button type="button" @click="notify('厂牌筛选')">厂牌 <svg viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></button>
              <button type="button" @click="notify('项目筛选')">项目 <svg viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></button>
              <button type="button" @click="notify('里程碑筛选')">里程碑 <svg viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></button>
              <button type="button" @click="notify('评论筛选')">评论 <svg viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></button>
              <button type="button" @click="notify('受派人筛选')">受派人 <svg viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></button>
              <button type="button" @click="notify('最新消息排序')"><svg viewBox="0 0 16 16"><path d="M3 4h10M3 8h7M3 12h4" /><path d="m12 10 2 2 2-2" /></svg>最新消息 <svg viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></button>
              <div class="layout-switch"><button :class="{ selected: listLayout === 'cards' }" type="button" aria-label="卡片布局" title="卡片布局" @click="listLayout = 'cards'"><svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="6" rx="1" /><rect x="4" y="14" width="16" height="6" rx="1" /></svg></button><button :class="{ selected: listLayout === 'rows' }" type="button" aria-label="列表布局" title="列表布局" @click="listLayout = 'rows'"><svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16" /></svg></button></div>
            </div>
          </header>
          <div class="pull-row" :class="{ compact: listLayout === 'cards' }" v-for="item in visiblePulls" :key="item.number">
            <input v-model="selected" type="checkbox" aria-label="选择拉取请求" />
            <svg class="pull-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="6" r="2" /><circle cx="18" cy="18" r="2" /><path d="M6 8v8a2 2 0 0 0 2 2h6M18 16V8a2 2 0 0 0-2-2h-2" /></svg>
            <div class="pull-copy"><button class="pull-title" type="button" @click="notify(`打开 #${item.number}`)">{{ item.title }}</button><div class="pull-meta">#{{ item.number }} · <button type="button" @click="notify('查看作者')">{{ item.author }}</button>{{ item.updated }} <span class="author-badge">合作者</span></div></div>
          </div>
          <div v-if="!visiblePulls.length" class="empty-state">没有匹配的拉取请求</div>
        </section>
      </main>
    </div>
    <Transition name="toast"><div v-if="toast" class="github-toast" role="status">{{ toast }}</div></Transition>
  </div>
</template>

<style scoped>
:global(html), :global(body), :global(#app) { min-height: 100%; }
:global(body) { background: #fff; color: #1f2328; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif; }
:global(button), :global(input) { font: inherit; }

.github-shell { min-height: 100vh; background: #fff; color: #1f2328; font-size: 15px; }
.github-topbar { height: 64px; display: flex; align-items: center; gap: 16px; padding: 0 20px; border-bottom: 1px solid #d8dee4; background: #f6f8fa; }
.icon-button, .profile-button, .account-avatar, .github-mark, .repo-crumb, .mainnav-item, .side-item, .new-pull, .filter-input, .clear-filter, .filter-search, .status-tab, .closed-tab, .sort-controls button, .layout-switch button, .pull-title, .pull-meta button, .filter-popover button { border: 0; background: transparent; color: inherit; cursor: pointer; }
.icon-button { height: 40px; min-width: 40px; display: inline-flex; align-items: center; justify-content: center; gap: 4px; color: #57606a; border: 1px solid #d0d7de; border-radius: 7px; }
.icon-button:hover, .profile-button:hover { background: #eaeef2; color: #1f2328; }
.icon-button svg { width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.icon-button .chevron, .profile-button .chevron { width: 14px; height: 14px; stroke-width: 2; }
.menu-button { display: none; }
.github-mark { width: 40px; height: 40px; padding: 0; color: #1f2328; }
.github-mark svg { width: 38px; height: 38px; }
.repo-crumb { display: inline-flex; align-items: center; gap: 11px; padding: 8px 0; font-size: 16px; color: #1f2328; }
.repo-crumb b { color: #57606a; font-weight: 400; }
.repo-crumb strong { font-weight: 650; }
.repo-crumb svg, .sort-controls svg { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.topbar-actions { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.global-search { width: 192px; height: 40px; display: flex; align-items: center; gap: 8px; border: 1px solid #d0d7de; border-radius: 7px; background: #fff; padding: 0 11px; color: #57606a; }
.global-search svg { width: 18px; height: 18px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; }
.global-search input { width: 100%; min-width: 0; border: 0; outline: 0; background: transparent; color: #1f2328; font-size: 14px; }
.global-search input::placeholder { color: #57606a; opacity: 1; }
.profile-button { height: 40px; display: inline-flex; align-items: center; gap: 4px; padding: 0 10px; border: 1px solid #d0d7de; border-radius: 7px; color: #57606a; }
.profile-button > svg:first-child { width: 20px; height: 20px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.topbar-divider { width: 1px; height: 24px; margin: 0 3px; background: #d8dee4; }
.account-avatar { width: 40px; height: 40px; border-radius: 50%; display: grid; place-items: center; background: #f0c14b; border: 1px solid #d5a52f; color: #8a5d00; font-weight: 700; font-size: 16px; }
.account-avatar span { width: 28px; height: 28px; display: grid; place-items: center; border: 2px solid currentColor; border-radius: 4px; }

.github-mainnav { height: 60px; display: flex; align-items: stretch; gap: 8px; padding: 0 20px; border-bottom: 1px solid #d8dee4; background: #fff; overflow-x: auto; }
.mainnav-item { position: relative; display: inline-flex; align-items: center; gap: 10px; padding: 0 10px; color: #1f2328; white-space: nowrap; font-size: 16px; }
.mainnav-item svg { width: 20px; height: 20px; fill: none; stroke: currentColor; stroke-width: 1.75; stroke-linecap: round; stroke-linejoin: round; }
.mainnav-item em { min-width: 24px; padding: 2px 7px; border-radius: 99px; background: #eaeef2; color: #57606a; font-size: 12px; font-style: normal; text-align: center; }
.mainnav-item.active { font-weight: 700; }
.mainnav-item.active::after { content: ""; position: absolute; right: 8px; bottom: -1px; left: 8px; height: 2px; background: #fd4a42; }

.github-body { display: flex; min-height: calc(100vh - 124px); }
.github-sidebar { position: relative; width: 320px; flex: 0 0 320px; min-height: calc(100vh - 124px); padding: 20px 10px 18px; border-right: 1px solid #d8dee4; background: #fff; }
.side-item { position: relative; width: 100%; height: 40px; display: flex; align-items: center; gap: 12px; padding: 0 18px; border-radius: 8px; color: #1f2328; text-align: left; font-size: 16px; }
.side-item:hover { background: #f6f8fa; }
.side-item.active { background: #eaeef2; font-weight: 650; }
.side-item.active::before { content: ""; position: absolute; left: -10px; top: 4px; bottom: 4px; width: 4px; border-radius: 0 3px 3px 0; background: #0969da; }
.side-item svg { width: 20px; height: 20px; flex: 0 0 auto; fill: none; stroke: #57606a; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.side-item.active svg { stroke: #57606a; }
.sidebar-rule { height: 1px; margin: 16px 0 17px; background: #d8dee4; }
.sidebar-bottom { position: absolute; right: 10px; bottom: 12px; left: 10px; }

.github-content { flex: 1; min-width: 0; padding: 34px 30px; }
.content-heading { display: flex; align-items: center; justify-content: space-between; gap: 18px; margin-bottom: 20px; }
.content-heading h1 { margin: 0; color: #1f2328; font-size: 26px; line-height: 1.2; font-weight: 650; letter-spacing: -.4px; }
.new-pull { height: 40px; padding: 0 16px; border-radius: 7px; background: #1f883d; color: #fff; font-size: 15px; font-weight: 650; box-shadow: inset 0 1px 0 rgba(255,255,255,.15); }
.new-pull:hover { background: #1a7f37; }
.filter-bar { position: relative; height: 40px; display: flex; align-items: stretch; border: 1px solid #d0d7de; border-radius: 7px; background: #fff; }
.filter-input { flex: 1; min-width: 0; padding: 0 14px; color: #1f2328; text-align: left; font-size: 16px; }
.clear-filter, .filter-search { width: 40px; display: grid; place-items: center; color: #57606a; }
.clear-filter svg, .filter-search svg { width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.clear-filter:hover, .filter-search:hover { color: #1f2328; background: #f6f8fa; }
.filter-popover { position: absolute; z-index: 5; top: 44px; left: 0; width: 240px; padding: 5px; border: 1px solid #d0d7de; border-radius: 7px; background: #fff; box-shadow: 0 8px 24px rgba(31,35,40,.15); }
.filter-popover button { width: 100%; padding: 8px 10px; border-radius: 5px; text-align: left; font-size: 13px; }
.filter-popover button:hover { background: #f6f8fa; }
.pull-list { margin-top: 20px; border: 1px solid #d0d7de; border-radius: 8px; overflow: hidden; }
.list-toolbar { min-height: 60px; display: flex; align-items: center; gap: 16px; padding: 0 20px; border-bottom: 1px solid #d8dee4; background: #f6f8fa; }
.select-all input, .pull-row > input { width: 20px; height: 20px; margin: 0; accent-color: #0969da; }
.select-all { display: grid; place-items: center; }
.status-tab, .closed-tab { height: 60px; display: inline-flex; align-items: center; gap: 9px; color: #1f2328; font-size: 15px; }
.status-tab { border-bottom: 2px solid #fd4a42; }
.status-tab em, .closed-tab em { padding: 3px 10px; border-radius: 99px; background: #eaeef2; color: #57606a; font-size: 12px; font-style: normal; }
.status-tab strong { font-weight: 700; }
.sort-controls { display: flex; align-items: center; gap: 3px; margin-left: auto; }
.sort-controls button { display: inline-flex; align-items: center; gap: 5px; padding: 8px 9px; color: #57606a; font-size: 14px; white-space: nowrap; }
.sort-controls button:hover { color: #1f2328; }
.sort-controls button svg { flex: 0 0 auto; }
.sort-controls button svg:first-child { width: 16px; height: 16px; }
.layout-switch { display: flex; align-items: center; margin-left: 3px; border: 1px solid #d0d7de; border-radius: 7px; overflow: hidden; }
.layout-switch button { width: 39px; height: 40px; display: grid; place-items: center; color: #57606a; }
.layout-switch button + button { border-left: 1px solid #d0d7de; }
.layout-switch button.selected { background: #fff; color: #1f2328; box-shadow: inset 0 0 0 1px #d0d7de; }
.layout-switch svg { width: 21px; height: 21px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.pull-row { min-height: 83px; display: flex; align-items: flex-start; gap: 14px; padding: 15px 20px; }
.pull-row.compact { min-height: 120px; align-items: center; }
.pull-row > input { margin-top: 4px; }
.pull-icon { width: 20px; height: 20px; flex: 0 0 auto; margin-top: 2px; fill: none; stroke: #1a7f37; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.pull-copy { min-width: 0; }
.pull-title { display: block; padding: 0; color: #1f2328; font-size: 20px; line-height: 1.25; font-weight: 650; text-align: left; }
.pull-title:hover { color: #0969da; }
.pull-meta { display: flex; align-items: center; gap: 3px; margin-top: 8px; color: #57606a; font-size: 14px; }
.pull-meta button { padding: 0; color: #57606a; text-decoration: underline; text-underline-offset: 2px; }
.pull-meta button:hover { color: #0969da; }
.author-badge { margin-left: 5px; padding: 3px 9px; border: 1px solid #d0d7de; border-radius: 99px; background: #f6f8fa; color: #57606a; font-size: 12px; }
.empty-state { padding: 32px; color: #57606a; text-align: center; }
.github-toast { position: fixed; right: 28px; bottom: 28px; z-index: 20; padding: 12px 16px; border-radius: 7px; background: #1f2328; color: #fff; box-shadow: 0 8px 24px rgba(31,35,40,.22); }
.toast-enter-active, .toast-leave-active { transition: opacity .18s ease, transform .18s ease; }
.toast-enter-from, .toast-leave-to { opacity: 0; transform: translateY(8px); }

@media (max-width: 1100px) {
  .github-sidebar { width: 250px; flex-basis: 250px; }
  .sort-controls button:nth-child(-n+3) { display: none; }
  .topbar-actions .icon-button:nth-of-type(4) { display: none; }
}
@media (max-width: 760px) {
  .github-topbar { height: 58px; gap: 9px; padding: 0 12px; }
  .menu-button { display: inline-flex; }
  .github-mark { width: 32px; }
  .github-mark svg { width: 32px; height: 32px; }
  .repo-crumb { font-size: 14px; gap: 7px; }
  .global-search { display: none; }
  .topbar-actions { gap: 5px; }
  .topbar-actions > .icon-button:nth-of-type(n+3), .profile-button, .topbar-divider { display: none; }
  .github-mainnav { height: 52px; padding: 0 10px; gap: 0; }
  .mainnav-item { padding: 0 9px; font-size: 13px; }
  .mainnav-item svg { width: 17px; height: 17px; }
  .mainnav-item span { display: none; }
  .mainnav-item.active span { display: inline; }
  .github-sidebar { display: none; }
  .github-content { padding: 22px 14px 36px; }
  .content-heading h1 { font-size: 22px; }
  .new-pull { padding: 0 11px; font-size: 13px; }
  .list-toolbar { gap: 8px; padding: 0 10px; }
  .sort-controls button { display: none; }
  .sort-controls button:last-of-type { display: inline-flex; padding: 7px 3px; }
  .layout-switch { margin-left: 0; }
  .pull-row { padding: 14px 12px; }
  .pull-title { font-size: 17px; }
  .pull-meta { flex-wrap: wrap; font-size: 13px; }
}
</style>
