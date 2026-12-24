<script setup>
import { ref, watch } from 'vue'
import { store, closeOverlay, MEAL_LABEL } from '../../store'
import {
  applyReplacePlanItem,
  loadLatestPlan,
  previewMealPlan,
  previewReplacePlanItem,
  saveMealPlan,
} from '../../api'
import { toast } from '../../ui'
import { recordUsage } from '../../usage'

const loading = ref(false)
const replacingId = ref(null)
const draftPlan = ref(null)
const draftReplace = ref(null)

watch(
  () => store.overlays.plan,
  async (open) => {
    if (!open) return
    draftPlan.value = null
    draftReplace.value = null
    if (!store.mealPlan) await loadLatestPlan()
  }
)

const shownPlan = () => draftPlan.value || store.mealPlan

const onGenerate = async () => {
  loading.value = true
  const res = await previewMealPlan('week', true)
  loading.value = false
  if (res?.code === 0) {
    draftPlan.value = res.data
    const plan = res.data || {}
    const mealCount = (plan.days || []).reduce((sum, d) => sum + (d.meals?.length || 0), 0)
    recordUsage('meal_plan', {
      title: `${plan.plan_type === 'day' ? '一日' : '一周'}膳食方案`,
      summary: `${(plan.summary_text || '已生成个性化食谱').slice(0, 80)}${mealCount ? ` · 共 ${mealCount} 餐` : ''}`,
      payload: { plan },
    })
    toast('请确认后再保存方案')
  } else toast(res?.message || '生成失败')
}

const onSaveDraft = async () => {
  if (!draftPlan.value) return
  loading.value = true
  const res = await saveMealPlan(draftPlan.value)
  loading.value = false
  if (res?.code === 0) {
    draftPlan.value = null
    toast('一周方案已保存')
  } else toast(res?.message || '保存失败')
}

const onCancelDraft = () => {
  draftPlan.value = null
  toast('已取消，仍使用上一份已保存方案')
}

const onReplace = async (item) => {
  replacingId.value = item.id
  const res = await previewReplacePlanItem(item.id, '换个相似热量的口味')
  replacingId.value = null
  if (res?.code === 0) {
    draftReplace.value = res.data
    toast('请确认后再替换该餐')
  } else {
    toast(res?.message || '替换失败')
  }
}

const onApplyReplace = async () => {
  const draft = draftReplace.value
  if (!draft?.id) return
  replacingId.value = draft.id
  const res = await applyReplacePlanItem(draft.id, {
    dish_name: draft.dish_name,
    ingredients: draft.ingredients || [],
    calories: draft.calories || 0,
    protein_g: draft.protein_g || 0,
    fat_g: draft.fat_g || 0,
    carbs_g: draft.carbs_g || 0,
    tip: draft.tip || '',
  })
  replacingId.value = null
  if (res?.code === 0) {
    await loadLatestPlan()
    draftReplace.value = null
    toast('已替换该餐')
  } else {
    toast(res?.message || '保存失败')
  }
}

const onCancelReplace = () => {
  draftReplace.value = null
  toast('已取消替换，原方案未改动')
}

const mealView = (m) => {
  if (draftReplace.value && draftReplace.value.id === m.id) return draftReplace.value
  return m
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
        <div class="card-title">🥗 一周膳食方案（按档案与冰箱库存编排）</div>
        <p class="muted">
          今天吃哪几道菜，在「吃什么呢」里生成并一键采用；这里只负责把整周排开做参考。生成后先预览，确认才保存。
        </p>
        <button class="btn btn-primary" style="margin-top:10px" :disabled="loading" @click="onGenerate">
          {{ loading ? 'AI 营养师编排中...' : '生成一周方案' }}
        </button>
        <div v-if="draftPlan" class="plan-confirm">
          <p class="muted">当前是草稿，确认后才会写入已保存方案。</p>
          <div class="plan-confirm-actions">
            <button class="btn btn-primary" :disabled="loading" @click="onSaveDraft">确认保存</button>
            <button class="btn btn-dark" :disabled="loading" @click="onCancelDraft">取消</button>
          </div>
        </div>
      </section>

      <template v-if="shownPlan()">
        <section class="card">
          <div class="card-title">📋 方案总览（已覆盖 {{ shownPlan().variety_count }} 种食材）{{ draftPlan ? ' · 草稿' : '' }}</div>
          <p class="muted">{{ shownPlan().summary_text }}</p>
        </section>

        <section class="card" v-for="day in shownPlan().days" :key="day.day_index">
          <div class="card-title">第 {{ day.day_index }} 天</div>
          <div v-for="m in day.meals" :key="m.id || `${day.day_index}-${m.meal_type}`" class="rz-food-item" style="align-items:flex-start;gap:8px">
            <div style="flex:1">
              <div class="rz-food-name">{{ MEAL_LABEL[mealView(m).meal_type] || mealView(m).meal_type }} · {{ mealView(m).dish_name }}</div>
              <div class="rz-food-sub">食材：{{ (mealView(m).ingredients || []).join('、') }}</div>
              <div class="rz-food-sub">约 {{ Math.round(mealView(m).calories) }} kcal · {{ mealView(m).tip }}</div>
            </div>
            <button
              v-if="m.id && !draftPlan"
              class="btn btn-dark"
              style="width:auto;padding:4px 10px;font-size:12px"
              :disabled="replacingId === m.id"
              @click="onReplace(m)"
            >
              {{ replacingId === m.id ? '...' : '换一换' }}
            </button>
          </div>
        </section>
        <section v-if="draftReplace" class="card plan-confirm">
          <div class="card-title">确认替换这一餐</div>
          <p class="muted">
            {{ draftReplace.before?.dish_name || '原餐' }} → {{ draftReplace.dish_name }}
          </p>
          <div class="plan-confirm-actions">
            <button class="btn btn-primary" :disabled="!!replacingId" @click="onApplyReplace">确认替换</button>
            <button class="btn btn-dark" :disabled="!!replacingId" @click="onCancelReplace">取消</button>
          </div>
        </section>
      </template>
      </div>
    </div>
  </div>
</template>
