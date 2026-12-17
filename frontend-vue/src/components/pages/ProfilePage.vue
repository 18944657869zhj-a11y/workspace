<script setup>
import { computed } from 'vue'
import { clearAuth, openOverlay, store } from '../../store'
import { DISCLAIMER } from '../../api'
import { toast } from '../../ui'

const nickname = computed(() => store.user?.nickname || '未登录访客')
const avatar = computed(() => store.user?.avatar || '🥬')

const icons = [
  { emoji: '📋', label: '健康档案', action: () => openOverlay('profileEdit') },
  { emoji: '🗓️', label: '膳食方案', action: () => openOverlay('plan') },
  { emoji: '🧊', label: '冰箱管家', action: () => openOverlay('fridge', 'main') },
  { emoji: '📚', label: '膳食指南', action: () => openOverlay('assistant', 'guide') },
]

const rows = ['📋 定制信息（健康档案）', '📄 用户服务协议', '🙈 隐私政策与免责声明', 'ℹ️ 关于我们']

const onRowClick = (label) => {
  if (label.includes('定制信息')) return openOverlay('profileEdit')
  if (label.includes('隐私政策') || label.includes('用户服务协议')) {
    alert(DISCLAIMER.replace(/<br\s*\/?>/g, '\n'))
    return
  }
  alert('膳识家 · AI 饮食管家\n拍一拍，吃得明白：识别、记餐、营养分析、膳食方案与冰箱管家。')
}

const onAuthBtn = () => {
  if (store.token) {
    clearAuth()
    toast('已退出登录')
    openOverlay('auth')
  } else {
    openOverlay('auth')
  }
}
</script>

<template>
  <div class="hero hero-profile">
    <div class="profile-head">
      <div class="avatar large">{{ avatar }}</div>
      <div class="nickname">{{ nickname }}</div>
    </div>
    <div class="profile-stats">
      <div><b>{{ store.meals.length }}</b><span>今日记餐</span></div>
      <div><b>{{ store.summary?.ingredient_variety?.current || 0 }}</b><span>今日食材</span></div>
      <div><b>{{ store.summary?.target?.calories || 2000 }}</b><span>目标kcal</span></div>
    </div>
  </div>
  <div class="body">
    <div class="icon-entries">
      <div class="ie" v-for="i in icons" :key="i.label" @click="i.action()">
        <span>{{ i.emoji }}</span><span>{{ i.label }}</span>
      </div>
    </div>
    <div class="profile-card">
      <div class="p-row" v-for="r in rows" :key="r" @click="onRowClick(r)">
        <span>{{ r }}</span><i>›</i>
      </div>
    </div>
    <button class="btn btn-dark" style="margin-top:14px" @click="onAuthBtn">
      {{ store.token ? '退出登录' : '登录 / 注册' }}
    </button>
  </div>
</template>
