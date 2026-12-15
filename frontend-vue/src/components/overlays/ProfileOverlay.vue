<script setup>
import { reactive, ref, watch } from 'vue'
import { store, closeOverlay } from '../../store'
import { loadProfile, saveProfile } from '../../api'
import { toast } from '../../ui'

const form = reactive({
  nickname: '',
  gender: 'female',
  age: 28,
  height_cm: 165,
  weight_kg: 58,
  activity_level: 'light',
  goal: 'balanced',
  allergensText: '',
  avoidText: '',
  prefText: '',
})
const saving = ref(false)

const syncFromStore = () => {
  const p = store.profile
  if (!p) return
  form.nickname = p.nickname || ''
  form.gender = p.gender || 'female'
  form.age = p.age || 28
  form.height_cm = p.height_cm || 165
  form.weight_kg = p.weight_kg || 58
  form.activity_level = p.activity_level || 'light'
  form.goal = p.goal || 'balanced'
  form.allergensText = (p.allergens || []).join('、')
  form.avoidText = (p.avoid_foods || []).join('、')
  form.prefText = (p.preferences || []).join('、')
}

watch(
  () => store.overlays.profileEdit,
  async (open) => {
    if (open) {
      if (!store.profile) await loadProfile()
      syncFromStore()
    }
  }
)

const splitList = (s) => s.split(/[、,，\s]+/).map((x) => x.trim()).filter(Boolean)

const onSave = async () => {
  saving.value = true
  const res = await saveProfile({
    nickname: form.nickname || undefined,
    gender: form.gender,
    age: Number(form.age),
    height_cm: Number(form.height_cm),
    weight_kg: Number(form.weight_kg),
    activity_level: form.activity_level,
    goal: form.goal,
    allergens: splitList(form.allergensText),
    avoid_foods: splitList(form.avoidText),
    preferences: splitList(form.prefText),
  })
  saving.value = false
  if (res?.code === 0) {
    toast('健康档案已更新，营养目标已重算')
    closeOverlay('profileEdit')
  } else {
    toast(res?.message || '保存失败')
  }
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.profileEdit }">
    <div class="feature-panel">
      <div class="f-hero">
        <div class="f-back" @click="closeOverlay('profileEdit')">←</div>
        <div class="f-title">个人健康档案</div>
      </div>
      <div class="f-body">
      <section class="card" v-if="store.profile?.daily_targets">
        <div class="card-title">📊 当前每日营养目标</div>
        <p class="muted">
          BMR {{ store.profile.daily_targets.bmr }} kcal · TDEE {{ store.profile.daily_targets.tdee }} kcal<br>
          每日目标：<b>{{ store.profile.daily_targets.calories }} kcal</b>（蛋白 {{ store.profile.daily_targets.protein_g }}g / 脂肪 {{ store.profile.daily_targets.fat_g }}g / 碳水 {{ store.profile.daily_targets.carbs_g }}g）
        </p>
      </section>

      <section class="card">
        <div class="card-title">📋 基础身体与目标</div>
        <div style="display:flex;flex-direction:column;gap:10px">
          <label>昵称 <input class="input" v-model="form.nickname" /></label>
          <label>性别
            <select class="input" v-model="form.gender">
              <option value="female">女</option>
              <option value="male">男</option>
            </select>
          </label>
          <div style="display:flex;gap:8px">
            <label style="flex:1">年龄 <input class="input" type="number" v-model="form.age" /></label>
            <label style="flex:1">身高(cm) <input class="input" type="number" v-model="form.height_cm" /></label>
            <label style="flex:1">体重(kg) <input class="input" type="number" v-model="form.weight_kg" /></label>
          </div>
          <label>活动强度
            <select class="input" v-model="form.activity_level">
              <option value="sedentary">久坐少动</option>
              <option value="light">轻度活动（每周1-3次）</option>
              <option value="moderate">中度活动（每周3-5次）</option>
              <option value="active">高强度运动</option>
            </select>
          </label>
          <label>饮食目标
            <select class="input" v-model="form.goal">
              <option value="balanced">均衡膳食</option>
              <option value="fat_loss">科学减脂</option>
              <option value="sugar_control">控糖稳糖</option>
              <option value="three_highs">三高管理</option>
              <option value="pregnancy">备孕/孕期营养</option>
            </select>
          </label>
          <label>过敏原（顿号/逗号分隔，食查查将硬拦截）
            <input class="input" v-model="form.allergensText" placeholder="例如：花生、牛奶、虾" />
          </label>
          <label>个人忌口
            <input class="input" v-model="form.avoidText" placeholder="例如：香菜、动物内脏" />
          </label>
          <label>口味偏好
            <input class="input" v-model="form.prefText" placeholder="例如：清淡、少辣" />
          </label>
        </div>
        <button class="btn btn-primary" style="margin-top:14px" :disabled="saving" @click="onSave">
          {{ saving ? '保存中...' : '保存并重算目标' }}
        </button>
      </section>
      </div>
    </div>
  </div>
</template>
