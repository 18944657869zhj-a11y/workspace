<script setup>
import { onMounted } from 'vue'
import { store, closeAllOverlays, openOverlay } from './store'
import { ui } from './ui'
import { loadHome, loadProfile, loadFridge } from './api'
import TabBar from './components/TabBar.vue'
import HomePage from './components/pages/HomePage.vue'
import RecordPage from './components/pages/RecordPage.vue'
import ShiyunPage from './components/pages/ShiyunPage.vue'
import ProfilePage from './components/pages/ProfilePage.vue'
import AuthOverlay from './components/overlays/AuthOverlay.vue'
import ProfileOverlay from './components/overlays/ProfileOverlay.vue'
import PlanOverlay from './components/overlays/PlanOverlay.vue'
import MealOverlay from './components/overlays/MealOverlay.vue'
import FridgeOverlay from './components/overlays/FridgeOverlay.vue'
import EatOverlay from './components/overlays/EatOverlay.vue'
import LabelOverlay from './components/overlays/LabelOverlay.vue'
import BoxOverlay from './components/overlays/BoxOverlay.vue'
import CookOverlay from './components/overlays/CookOverlay.vue'
import AssistantOverlay from './components/overlays/AssistantOverlay.vue'
import UsageOverlay from './components/overlays/UsageOverlay.vue'

onMounted(async () => {
  if (store.token) {
    // 冰箱食材名单也要拿：方案结果据此把「你冰箱里有的」食材标蓝
    await Promise.all([loadProfile(), loadHome(), loadFridge()])
    // 新注册用户未完善档案时，进入即强制填写个人信息
    if (store.profile && store.profile.completed === false) store.onboarding = true
  } else {
    openOverlay('auth')
  }
  document.addEventListener('click', (e) => {
    const t = e.target
    if (t.tagName !== 'BUTTON') return
    if (t.textContent === '回到首页') closeAllOverlays()
    if (t.textContent === '分享到微信') alert('分享功能需在微信环境内使用')
  })
})
</script>

<template>
  <div class="page" :class="{ active: store.activeTab === 'home' }"><HomePage /></div>
  <div class="page" :class="{ active: store.activeTab === 'record' }"><RecordPage /></div>
  <div class="page" :class="{ active: store.activeTab === 'shiyun' }"><ShiyunPage /></div>
  <div class="page" :class="{ active: store.activeTab === 'profile' }"><ProfilePage /></div>

  <AuthOverlay />
  <ProfileOverlay />
  <PlanOverlay />
  <MealOverlay />
  <FridgeOverlay />
  <EatOverlay />
  <LabelOverlay />
  <BoxOverlay />
  <CookOverlay />
  <AssistantOverlay />
  <UsageOverlay />

  <TabBar />

  <div class="toast" v-if="ui.toast">{{ ui.toast }}</div>
</template>
