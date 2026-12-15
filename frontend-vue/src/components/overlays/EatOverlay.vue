<script setup>
import { ref } from 'vue'
import { store, setStep, closeOverlay, openOverlay } from '../../store'
import { API_BASE, safeJson, streamPost, orderResultHtml } from '../../api'
import { toast } from '../../ui'
import { useStepLoader } from '../../composables/useStepLoader'

const eatStyle = ref('膳食均衡')
const meal = ref('午餐')
const people = ref('1人')

const { html: loaderHtml, stage, finish } = useStepLoader()
const draft = ref('')
const orderLoading = ref(false)
const orderResult = ref('')
const menuFile2 = ref(null)

const styles = [
  { style: '膳食均衡', emoji: '🥗' },
  { style: '我想放纵……', emoji: '🍔🍟' },
]

const recommend = async () => {
  setStep('eat', 'loading')
  draft.value = ''
  const body = new FormData()
  body.append('meal_type', meal.value)
  body.append('people_count', parseInt(people.value))
  let streaming = false
  const streamed = await streamPost('/what-to-eat/recipes/stream', body, (ev) => {
    if (ev.type === 'stage') stage(ev.name)
    else if (ev.type === 'delta') {
      draft.value += ev.text
      // 第一个字到达就切到结果页，后面边生成边往下长，不再整段跳出来
      if (!streaming) {
        streaming = true
        setStep('eat', 'result')
      }
    } else if (ev.type === 'error') toast(ev.message || '生成失败，请重试')
  })
  finish()
  if (!streamed || !streaming) {
    setStep('eat', 'style')
    toast('推荐服务暂不可用，请稍后重试')
  }
}

const pickOrderFile = () => menuFile2.value?.click()

const onOrderFileChange = async (e) => {
  if (!e.target.files.length) return
  orderLoading.value = true
  orderResult.value = ''
  const fd = new FormData()
  fd.append('image', e.target.files[0])
  const d = await safeJson(`${API_BASE}/what-to-eat/order-check`, { method: 'POST', body: fd })
  orderLoading.value = false
  orderResult.value =
    d?.code === 0 ? orderResultHtml(d) : `<div class="f-empty">${d?.message || '识别失败，请重试'}</div>`
}

const share = () => toast('分享需在微信环境内使用（学习复刻暂不接入）')

const jumpBox = () => {
  closeOverlay('eat')
  openOverlay('box', 'main')
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.eat }">
    <div class="feature-panel">
      <!-- 主页 -->
      <div class="fstep" v-show="store.steps.eat === 'main'">
        <div class="f-hero">
          <div class="f-back" @click="closeOverlay('eat')">←</div>
          <div class="f-title">吃什么呢</div>
          <div class="hero-row"><div class="f-desc big">让我来帮你解决人类最大难题：<b>吃啥</b></div><div class="hero-art">🥝📱</div></div>
        </div>
        <div class="f-body">
          <div class="meal-info-card">
            <div class="mi-title">用餐信息</div>
            <div class="mi-pickers">
              <div class="mi-picker"><span>🍚</span><select v-model="meal"><option>早餐</option><option>午餐</option><option>晚餐</option><option>加餐</option></select><i>▾</i></div>
              <div class="mi-picker"><span>🥢</span><select v-model="people"><option>1人</option><option>2人</option><option>3人</option><option>4人</option></select><i>▾</i></div>
            </div>
          </div>
          <button class="btn btn-primary" @click="setStep('eat', 'style')">下一步</button>
          <button class="btn btn-dark iconbtn" @click="setStep('eat', 'order')">📋 帮我点菜</button>
          <button class="btn btn-dark iconbtn" @click="jumpBox">🎭 抽象盲盒</button>
        </div>
      </div>

      <!-- 风格选择 -->
      <div class="fstep" v-show="store.steps.eat === 'style'">
        <div class="f-hero"><div class="f-back" @click="setStep('eat', 'main')">←</div><div class="f-desc big">想吃什么呢？</div><div class="hero-art">🥝🤔</div></div>
        <div class="f-body">
          <div class="style-card" v-for="s in styles" :key="s.style" :class="{ on: eatStyle === s.style }" @click="eatStyle = s.style">
            <div class="style-emoji">{{ s.emoji }}</div><div>{{ s.style }}</div>
          </div>
          <div class="rz-actions" style="margin-top:24px">
            <button class="btn btn-dark half" @click="setStep('eat', 'main')">上一步</button>
            <button class="btn btn-primary half" @click="recommend">给我推荐</button>
          </div>
        </div>
      </div>

      <!-- loading（后端真实阶段） -->
      <div class="fstep" v-show="store.steps.eat === 'loading'">
        <div class="hero-mascot-bar">🥝 青小橙</div>
        <div class="f-body">
          <div class="step-loader" v-html="loaderHtml"></div>
        </div>
      </div>

      <!-- 结果 -->
      <div class="fstep" v-show="store.steps.eat === 'result'">
        <div class="f-hero"><div class="f-back" @click="setStep('eat', 'style')">←</div><button class="share-btn" @click="share">⇪ 分享</button><div class="f-desc big">根据你的需要，结合膳食平衡和美味，推荐给你以下方案。</div><div class="hero-art">🥝👨‍🍳</div></div>
        <div class="f-body"><pre class="eat-stream">{{ draft }}</pre></div>
      </div>

      <!-- 点菜入口 -->
      <div class="fstep" v-show="store.steps.eat === 'order'">
        <div class="f-hero"><div class="f-back" @click="setStep('eat', 'main')">←</div><div class="f-desc big">选择困难？外语菜单？预算控制？我来解决！提供两套方案任你选。</div><div class="hero-art">🥝👨‍🍳</div></div>
        <div class="f-body">
          <div class="meal-info-card"><div class="mi-title">用餐信息</div><div class="mi-pickers">
            <div class="mi-picker"><span>🍚</span><select><option>午餐</option><option>晚餐</option></select><i>▾</i></div>
            <div class="mi-picker"><span>🥢</span><select><option>1人</option><option>2人</option></select><i>▾</i></div>
          </div></div>
          <label class="camera-btn"><input ref="menuFile2" type="file" accept="image/*" hidden @change="onOrderFileChange">📷 拍照/上传</label>
          <div class="sample-row three">
            <div class="sample"><div class="sample-img">📱</div><div class="sample-label">线上点单截图</div></div>
            <div class="sample"><div class="sample-img">📖</div><div class="sample-label">线下菜单照片</div></div>
            <div class="sample"><div class="sample-img">✍️</div><div class="sample-label">手写/文字列表</div></div>
          </div>
          <button class="btn btn-primary" style="margin-top:20px" @click="pickOrderFile">有菜单，帮我点菜</button>
          <div class="f-loading" v-show="orderLoading">🥝 正在识别菜单…</div>
          <div v-html="orderResult"></div>
        </div>
      </div>
    </div>
  </div>
</template>
