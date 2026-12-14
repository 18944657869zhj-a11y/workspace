<script setup>
import { onMounted } from 'vue'
import { store, closeAllOverlays } from './store'
import { loadHome } from './api'
import TabBar from './components/TabBar.vue'
import HomePage from './components/pages/HomePage.vue'
import RecordPage from './components/pages/RecordPage.vue'
import ShiyunPage from './components/pages/ShiyunPage.vue'
import ProfilePage from './components/pages/ProfilePage.vue'
import MealOverlay from './components/overlays/MealOverlay.vue'
import FridgeOverlay from './components/overlays/FridgeOverlay.vue'
import EatOverlay from './components/overlays/EatOverlay.vue'
import LabelOverlay from './components/overlays/LabelOverlay.vue'
import BoxOverlay from './components/overlays/BoxOverlay.vue'
import CookOverlay from './components/overlays/CookOverlay.vue'

onMounted(() => {
  loadHome()
  // 全局事件委托：兼容 v-html 渲染的「回到首页」「分享到微信」按钮（与原版行为一致）
  document.addEventListener('click', (e) => {
    const t = e.target
    if (t.tagName !== 'BUTTON') return
    if (t.textContent === '回到首页') closeAllOverlays()
    if (t.textContent === '分享到微信') alert('分享功能需在微信环境内使用（学习复刻暂不接入）')
  })
})
</script>

<template>
  <!-- ============ 三餐（首页） ============ -->
  <div class="page" :class="{ active: store.activeTab === 'home' }"><HomePage /></div>
  <!-- ============ 四季 ============ -->
  <div class="page" :class="{ active: store.activeTab === 'record' }"><RecordPage /></div>
  <!-- ============ 食韵 ============ -->
  <div class="page" :class="{ active: store.activeTab === 'shiyun' }"><ShiyunPage /></div>
  <!-- ============ 我的 ============ -->
  <div class="page" :class="{ active: store.activeTab === 'profile' }"><ProfilePage /></div>

  <!-- ============ 覆盖层 ============ -->
  <MealOverlay />
  <FridgeOverlay />
  <EatOverlay />
  <LabelOverlay />
  <BoxOverlay />
  <CookOverlay />

  <!-- ============ 底部 tabBar ============ -->
  <TabBar />
</template>
