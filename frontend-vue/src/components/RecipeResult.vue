<script setup>
import { computed, ref, watch } from 'vue'
import { store, MEAL_KEY, applyPlan, isFridgeItem as isFridge } from '../store'
import { parseRecipeText, replaceDish } from '../api'
import { toast } from '../ui'

// 吃什么呢 / 烹饪助手 共用这一套结果界面：同一份流式文本 → 同一套卡片
// mode 决定展示重点：eat 讲「为什么吃它」，cook 讲「用多少、怎么下锅」
const props = defineProps({
  title: { type: String, default: '推荐结果' },
  text: { type: String, default: '' },
  mealType: { type: String, default: '午餐' },
  mode: { type: String, default: 'eat' },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['back', 'ask'])

const parsed = computed(() => parseRecipeText(props.text))
// 换过的菜按卡片下标覆盖，重新生成时清空
const overrides = ref({})
watch(() => props.text, () => { overrides.value = {} })
const dishes = computed(() => parsed.value.dishes.map((d, i) => ({ ...d, ...(overrides.value[i] || {}) })))

const allIngredients = computed(() => [...new Set(dishes.value.flatMap((d) => d.ingredients))])
const fridgeHits = computed(() => allIngredients.value.filter(isFridge))
const mealKey = computed(() => MEAL_KEY[props.mealType])
const adopted = computed(() => Boolean(store.appliedPlan?.meals?.[mealKey.value]?.ingredients?.length))
const isEat = computed(() => props.mode !== 'cook')

const apply = () => {
  if (!allIngredients.value.length) return toast('这一餐还没生成食材，等生成完再采用')
  applyPlan(mealKey.value, dishes.value.map((d) => d.name), allIngredients.value)
  toast(`已应用到「三餐 · 日记」的${props.mealType}`)
}

const swapping = ref(-1)
const swap = async (index) => {
  const dish = dishes.value[index]
  swapping.value = index
  try {
    const next = await replaceDish({
      dish_name: dish.name,
      meal_type: props.mealType,
      ingredients: dish.ingredients.join('、'),
      avoid: dishes.value.map((d) => d.name),
      reason: isEat.value ? '换个口味，别比原来更麻烦' : '换个更省事的做法',
    })
    overrides.value = {
      ...overrides.value,
      [index]: {
        name: next.name || dish.name,
        ingredients: next.ingredients || [],
        amount: next.amount || '',
        reason: next.reason || '',
        steps: next.steps || [],
        timeMin: next.time_min || 0,
      },
    }
    toast('换了一道')
  } catch (e) {
    toast(e.message || '换菜失败，请重试')
  }
  swapping.value = -1
}

const followup = ref('')
const send = () => {
  const q = followup.value.trim()
  if (!q) return
  followup.value = ''
  emit('ask', q)
}
</script>

<template>
  <div class="fstep">
    <div class="f-hero">
      <div class="f-back" @click="emit('back')">←</div>
      <div class="f-title">{{ title }}</div>
      <div class="hero-row">
        <div class="f-desc big">
          {{ isEat ? '按你的档案、今天缺的营养和冰箱临期情况配这一餐，用到的冰箱食材标蓝。' : '照着步骤做就行，火候和时间都写清了。' }}
        </div>
        <div class="hero-art">{{ isEat ? '🥝👨‍🍳' : '🥝🍳' }}</div>
      </div>
    </div>
    <div class="f-body">
      <div class="rr-meta">
        <span class="rr-pill">🍽 {{ mealType }}</span>
        <span class="rr-pill" v-if="dishes.length">{{ dishes.length }} 道菜</span>
        <span class="rr-pill rr-pill-fridge" v-if="isEat && fridgeHits.length">🧊 用到 {{ fridgeHits.length }} 样冰箱食材</span>
      </div>

      <div class="rr-loading" v-if="loading && !dishes.length">🥝 正在按你的档案和冰箱库存编排…</div>

      <div class="rr-card" v-for="(d, i) in dishes" :key="i">
        <div class="rr-head">
          <span class="rr-no">{{ i + 1 }}</span>
          <div class="rr-name">{{ d.name }}</div>
          <span class="rr-time" v-if="d.timeMin">⏱ {{ d.timeMin }} 分钟</span>
          <span class="rr-time" v-if="d.kcal">🔥 {{ d.kcal }} kcal</span>
          <button class="rr-swap" :disabled="swapping === i" @click="swap(i)">
            {{ swapping === i ? '换…' : '换一换' }}
          </button>
        </div>
        <div class="rr-ing" v-if="d.ingredients.length">
          <span
            v-for="ing in d.ingredients"
            :key="ing"
            class="rr-chip"
            :class="{ 'rr-chip-fridge': isFridge(ing) }"
          >{{ ing }}</span>
        </div>
        <div class="rr-amount" v-if="!isEat && d.amount">⚖️ {{ d.amount }}</div>
        <div class="rr-reason" v-if="isEat && d.reason">💡 {{ d.reason }}</div>
        <ol class="rr-steps" v-if="!isEat && d.steps.length">
          <li v-for="(st, j) in d.steps" :key="j">{{ st }}</li>
        </ol>
      </div>

      <div class="rr-total" v-if="parsed.total">{{ parsed.total }}</div>
      <div class="rr-tip" v-if="parsed.tip">💡 {{ parsed.tip }}</div>

      <template v-if="dishes.length">
        <button class="btn btn-primary" style="margin-top:12px" @click="apply">
          {{ adopted ? '重新应用到' : '采用此方案' }}·{{ mealType }}
        </button>
        <div class="rr-note" v-if="adopted">
          已应用到「三餐 · 日记」，标签记的是单个食材，可在日记里点开删改。实际吃了什么以你拍照/手填的记录为准。
        </div>
        <div class="f-search wrap" style="margin-top:12px">
          <input
            v-model="followup"
            :placeholder="isEat ? '不满意？再说一句：少放辣、换更快的做法…' : '想调一下？比如：火候再写细一点'"
            @keyup.enter="send"
          >
          <span @click="send">➤</span>
        </div>
      </template>
    </div>
  </div>
</template>
