<script setup>
import { localDate } from '../api'
import { INGREDIENT_CATEGORIES, INGREDIENT_LOCATIONS, LEFTOVER_CATEGORY } from '../fridge-utils'

const item = defineModel({ type: Object, required: true })
defineProps({
  index: { type: Number, default: 0 },
  removable: { type: Boolean, default: false },
  showAi: { type: Boolean, default: false },
  showHead: { type: Boolean, default: true },
})
const emit = defineEmits(['remove'])

const estimated = (field) => item.value.estimated_fields?.includes(field)
const changeType = () => {
  if (item.value.item_type === 'leftover') item.value.category = LEFTOVER_CATEGORY
  else if (item.value.category === LEFTOVER_CATEGORY) item.value.category = '蔬果'
}
const updateExp = (useTodayFallback = false) => {
  const days = Number(item.value.shelf_life_days)
  const baseDate = item.value.production_date || (useTodayFallback ? localDate() : '')
  if (!baseDate || !Number.isInteger(days) || days <= 0 || days > 3650) return
  const d = new Date(`${baseDate}T00:00:00`)
  if (Number.isNaN(d.getTime())) return
  d.setDate(d.getDate() + days)
  item.value.expiry_date = localDate(d)
}
</script>

<template>
  <div class="draft-card">
    <div v-if="showHead" class="draft-head">
      <b>物品 {{ index + 1 }}</b>
      <button v-if="removable" type="button" class="f-text-btn danger" @click="emit('remove')">移除此项</button>
    </div>
    <div class="type-switch">
      <button type="button" :class="{ on: item.item_type !== 'leftover' }" @click="item.item_type = 'ingredient'; changeType()">食材</button>
      <button type="button" :class="{ on: item.item_type === 'leftover' }" @click="item.item_type = 'leftover'; changeType()">剩菜熟食</button>
    </div>
    <div class="form-card">
      <label class="form-row"><span>名称</span><input v-model="item.name" placeholder="请输入名称" maxlength="50"></label>
      <label class="form-row"><span>别名</span><input v-model="item.alias" placeholder="可选，便于搜索" maxlength="50"></label>
      <label v-if="item.item_type !== 'leftover'" class="form-row"><span>食材类型 <small v-if="showAi && estimated('category')" class="ai-tag">AI建议</small></span>
        <select v-model="item.category"><option v-for="c in INGREDIENT_CATEGORIES" :key="c" :value="c">{{ c }}</option></select>
      </label>
      <label class="form-row"><span>数量</span><input v-model="item.quantity" placeholder="如 3个、500g、1盒" maxlength="30"></label>
      <label class="form-row"><span>存放位置 <small v-if="showAi && estimated('location')" class="ai-tag">AI建议</small></span>
        <select v-model="item.location"><option v-for="loc in INGREDIENT_LOCATIONS" :key="loc" :value="loc">{{ loc }}</option></select>
      </label>
      <label class="form-row"><span>{{ item.item_type === 'leftover' ? '放入冰箱日期' : '生产日期' }}</span><input v-model="item.production_date" type="date" @change="updateExp(false)"></label>
      <label class="form-row"><span>{{ item.item_type === 'leftover' ? '建议食用天数' : '保质期(天)' }} <small v-if="showAi && estimated('shelf_life_days')" class="ai-tag">AI建议</small></span>
        <input v-model.number="item.shelf_life_days" type="number" min="1" max="3650" placeholder="未知可留空" @input="updateExp(true)">
      </label>
      <label class="form-row"><span>{{ item.item_type === 'leftover' ? '建议食用期限' : '到期日' }}</span><input v-model="item.expiry_date" type="date"></label>
      <label class="form-row"><span>备注</span><input v-model="item.note" placeholder="可选" maxlength="200"></label>
    </div>
  </div>
</template>
