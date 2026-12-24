<script setup>
import { computed } from 'vue'
import { clearAuth, openOverlay, store } from '../../store'
import { DISCLAIMER } from '../../api'
import { toast } from '../../ui'

const GOAL_LABEL = {
  balanced: '均衡膳食',
  fat_loss: '科学减脂',
  sugar_control: '控糖稳糖',
  three_highs: '三高管理',
  pregnancy: '备孕/孕期',
}

const nickname = computed(() => store.user?.nickname || '未登录访客')
const avatar = computed(() => store.user?.avatar || '🥬')
// 档案完成后才展示目标与 BMI，未填写时引导去完善
const hasProfile = computed(() => store.profile?.completed !== false && !!store.profile?.daily_targets)
const goalText = computed(() => GOAL_LABEL[store.profile?.goal] || '均衡膳食')
const targetKcal = computed(() => store.summary?.target?.calories || store.profile?.daily_targets?.calories || 0)
const bmi = computed(() => {
  const h = Number(store.profile?.height_cm) / 100
  const w = Number(store.profile?.weight_kg)
  if (!h || !w) return 0
  return Math.round((w / (h * h)) * 10) / 10
})
const bmiLabel = computed(() => {
  if (!bmi.value) return ''
  if (bmi.value < 18.5) return '偏瘦'
  if (bmi.value < 24) return '正常'
  if (bmi.value < 28) return '超重'
  return '肥胖'
})

const openProfile = () => {
  // 新注册但尚未填写的用户，进入强制引导模式
  if (store.profile && store.profile.completed === false) {
    store.onboarding = true
    return
  }
  openOverlay('profileEdit')
}

const onRowClick = (label) => {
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
  <div class="hero hero-profile pf-hero">
    <div class="profile-head">
      <div class="avatar large">{{ avatar }}</div>
      <div class="nickname">{{ nickname }}</div>
      <div class="profile-goal-chip" v-if="hasProfile">
        {{ goalText }}<template v-if="bmi"> · BMI {{ bmi }} {{ bmiLabel }}</template>
      </div>
      <div class="profile-goal-chip ghost" v-else>还没完善健康档案，去填写专属营养目标吧</div>
    </div>
    <div class="profile-stats">
      <div class="pstat"><b>{{ store.meals.length }}</b><span>今日记餐</span></div>
      <div class="pstat"><b>{{ store.summary?.ingredient_variety?.current || 0 }}</b><span>今日食材</span></div>
      <div class="pstat"><b>{{ targetKcal || '—' }}</b><span>目标 kcal</span></div>
    </div>
  </div>

  <div class="body">
    <!-- 仅保留健康档案与功能使用记录两个入口 -->
    <div class="profile-entries">
      <div class="profile-entry" @click="openProfile">
        <span class="pe-icon">📋</span>
        <div class="pe-main">
          <b>健康档案</b>
          <small>{{ hasProfile ? '个人信息、营养目标与长期记忆' : '完善个人信息，生成专属营养目标' }}</small>
        </div>
        <span class="pe-arrow">›</span>
      </div>
      <div class="profile-entry" @click="openOverlay('usage')">
        <span class="pe-icon">🧾</span>
        <div class="pe-main">
          <b>功能使用记录</b>
          <small>查看每个功能的使用记录与生成结果</small>
        </div>
        <span class="pe-arrow">›</span>
      </div>
    </div>

    <div class="profile-card">
      <div class="p-row" @click="onRowClick('用户服务协议')">
        <span>📄 用户服务协议</span><i>›</i>
      </div>
      <div class="p-row" @click="onRowClick('隐私政策与免责声明')">
        <span>🙈 隐私政策与免责声明</span><i>›</i>
      </div>
      <div class="p-row" @click="onRowClick('关于我们')">
        <span>ℹ️ 关于我们</span><i>›</i>
      </div>
    </div>

    <button class="btn btn-dark" style="margin-top:14px" @click="onAuthBtn">
      {{ store.token ? '退出登录' : '登录 / 注册' }}
    </button>
  </div>
</template>
