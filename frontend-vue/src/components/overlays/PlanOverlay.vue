<script setup>
import { ref, watch } from 'vue'
import { store, closeOverlay, MEAL_LABEL } from '../../store'
import { generateMealPlan, loadLatestPlan, replacePlanItem } from '../../api'
import { toast } from '../../ui'

const planType = ref('day')
const loading = ref(false)
const replacingId = ref(null)

watch(
  () => store.overlays.plan,
  async (open) => {
    if (open && !store.mealPlan) {
      await loadLatestPlan()
    }
  }
)

const onGenerate = async () => {
  loading.value = true
  const res = await generateMealPlan(planType.value, true)
  loading.value = false
  if (res?.code === 0) toast('膳食方案已生成')
  else toast(res?.message || '生成失败')
}

const onReplace = async (item) => {
  replacingId.value = item.id
  const res = await replacePlanItem(item.id, '换个相似热量的口味')
  replacingId.value = null
  if (res?.code === 0) {
    Object.assign(item, res.data)
    toast('已替换该餐')
  } else {
    toast(res?.message || '替换失败')
  }
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.plan }">
    <div class="feature-panel">
      <div class="f-hero">
        <div class="f-back" @click="closeOverlay('plan')">←</div>
        <div class="f-title">个性化膳食方案</div>
      </div>
      <div class="f-body">
      <section class="card">
        <div class="card-title">🥗 按档案与冰箱库存定制</div>
        <div class="btn-row" style="margin-top:8px">
          <button class="btn half" :class="planType === 'day' ? 'btn-primary' : 'btn-dark'" @click="planType = 'day'">一日方案</button>
          <button class="btn half" :class="planType === 'week' ? 'btn-primary' : 'btn-dark'" @click="planType = 'week'">一周方案</button>
        </div>
        <button class="btn btn-primary" style="margin-top:10px" :disabled="loading" @click="onGenerate">
          {{ loading ? 'AI 营养师编排中...' : '生成专属膳食方案' }}
        </button>
      </section>

      <template v-if="store.mealPlan">
        <section class="card">
          <div class="card-title">📋 方案总览（已覆盖 {{ store.mealPlan.variety_count }} 种食材）</div>
          <p class="muted">{{ store.mealPlan.summary_text }}</p>
        </section>

        <section class="card" v-for="day in store.mealPlan.days" :key="day.day_index">
          <div class="card-title">第 {{ day.day_index }} 天</div>
          <div v-for="m in day.meals" :key="m.id" class="rz-food-item" style="align-items:flex-start;gap:8px">
            <div style="flex:1">
              <div class="rz-food-name">{{ MEAL_LABEL[m.meal_type] || m.meal_type }} · {{ m.dish_name }}</div>
              <div class="rz-food-sub">食材：{{ (m.ingredients || []).join('、') }}</div>
              <div class="rz-food-sub">约 {{ Math.round(m.calories) }} kcal · {{ m.tip }}</div>
            </div>
            <button class="btn btn-dark" style="width:auto;padding:4px 10px;font-size:12px" :disabled="replacingId === m.id" @click="onReplace(m)">
              {{ replacingId === m.id ? '...' : '换一换' }}
            </button>
          </div>
        </section>
      </template>
      </div>
    </div>
  </div>
</template>
