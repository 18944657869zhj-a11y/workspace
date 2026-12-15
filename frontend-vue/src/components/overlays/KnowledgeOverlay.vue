<script setup>
import { ref } from 'vue'
import { store, closeOverlay } from '../../store'
import { askKnowledge } from '../../api'
import { toast } from '../../ui'

const question = ref('')
const loading = ref(false)
const answer = ref('')
const sources = ref([])
const offlineMsg = ref('')

// 常见问题做成一键提问，省得用户不知道能问什么
const suggestions = [
  '每天吃多少盐比较合适？',
  '孕妇需要重点补哪些营养素？',
  '孩子早餐怎么搭配？',
  '每天要喝多少水？',
]

const ask = async (preset) => {
  const q = (preset ?? question.value).trim()
  if (q.length < 2) return toast('先输入一个营养问题')
  question.value = q
  loading.value = true
  answer.value = ''
  sources.value = []
  offlineMsg.value = ''

  const data = await askKnowledge(q)
  loading.value = false
  if (data?.offline) {
    offlineMsg.value = data.message
    return
  }
  answer.value = data.answer || ''
  sources.value = data.sources || []
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.knowledge }">
    <div class="feature-panel">
      <div class="fstep">
        <div class="f-hero">
          <div class="f-back" @click="closeOverlay('knowledge')">←</div>
          <div class="f-title">膳食指南问答</div>
          <div class="hero-row">
            <div class="f-desc big">答案只依据《中国居民膳食指南（2022）》，每条都会标出出处，查不到就直说。</div>
            <div class="hero-art">📖</div>
          </div>
        </div>
        <div class="f-body">
          <div class="f-search">
            <input v-model="question" placeholder="比如：每天吃多少盐合适？" @keyup.enter="ask()" />
            <button class="kn-send" :disabled="loading" @click="ask()">提问</button>
          </div>
          <div class="kn-chips">
            <span class="f-chip" v-for="s in suggestions" :key="s" @click="ask(s)">{{ s }}</span>
          </div>

          <div class="f-loading" v-show="loading">📖 正在翻指南…</div>
          <div class="f-empty" v-if="offlineMsg">{{ offlineMsg }}</div>

          <div class="card" v-if="answer">
            <div class="kn-answer">{{ answer }}</div>
            <div class="kn-source" v-for="src in sources" :key="src.ref">
              <div class="kn-source-head">
                <b>[{{ src.ref }}]</b> 《{{ src.source }}》· {{ src.section }}
                <span class="kn-score">相关度 {{ src.score }}</span>
              </div>
              <div class="kn-snippet">{{ src.snippet }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
