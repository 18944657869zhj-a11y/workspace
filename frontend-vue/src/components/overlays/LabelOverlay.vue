<script setup>
import { ref } from 'vue'
import { store, setStep, closeOverlay } from '../../store'
import { API_BASE, compressImage, safeJson } from '../../api'
import { labelResultHtml } from '../../result-html'
import { recordUsage } from '../../usage'
import { toast } from '../../ui'

const resultHtml = ref('')
const loading = ref(false)

const onFileChange = async (e) => {
  if (!e.target.files.length) return
  loading.value = true
  resultHtml.value = ''
  const compressed = await compressImage(e.target.files[0])
  const fd = new FormData()
  fd.append('image', compressed)
  const d = await safeJson(`${API_BASE}/label/check`, { method: 'POST', body: fd })
  loading.value = false
  if (d?.code === 0) {
    resultHtml.value = labelResultHtml(d.data)
    recordUsage('label_check', {
      title: '配料表解读',
      summary: `${d.data?.verdict || '解读完成'} · 安全评分 ${d.data?.score ?? '-'}/10`,
      payload: { result: d.data },
    })
  } else resultHtml.value = `<div class="f-empty">${d?.message || '解读失败，请重试'}</div>`
}

const soon = (name) => toast(`${name}：二期功能，敬请期待`)
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.label }">
    <div class="feature-panel">
      <!-- 主页：4 入口 -->
      <div class="fstep" v-show="store.steps.label === 'main'">
        <div class="f-hero"><div class="f-back" @click="closeOverlay('label')">←</div><div class="f-title">食查查</div><div class="hero-row"><div class="f-desc big">欢迎来到「食查查」，图片、进口、比较、配料…让我们一起查个究竟吧！</div><div class="hero-art">🥝🔍</div></div></div>
        <div class="f-body">
          <div class="entry-list">
            <div class="entry-row" @click="setStep('label', 'photo')"><div class="entry-icon">🔬</div><div><b>查配料表</b><small>支持食品、饮品、补剂，多语言识别</small></div><span>›</span></div>
            <div class="entry-row" @click="soon('真进口')"><div class="entry-icon">🚢</div><div><b>真进口？</b><small>为你查询「进口」食品的前世今生</small></div><span>›</span></div>
            <div class="entry-row" @click="soon('比一比')"><div class="entry-icon">🥫</div><div><b>比一比？</b><small>全面对比，看哪款最适合你和家人</small></div><span>›</span></div>
            <div class="entry-row" @click="soon('这是啥')"><div class="entry-icon">🍜</div><div><b>这是啥？</b><small>告诉你是啥、怎么做、哪里吃</small></div><span>›</span></div>
          </div>
        </div>
      </div>

      <!-- 查配料表：拍照 -->
      <div class="fstep" v-show="store.steps.label === 'photo'">
        <div class="f-hero"><div class="f-back" @click="setStep('label', 'main')">←</div><div class="f-desc big">善用科技，拒绝狠活<br><small>可以拍食品/饮品/补剂的配料和营养成分表哦</small></div><div class="hero-art">🥝</div></div>
        <div class="f-body">
          <label class="camera-btn"><input type="file" accept="image/*" hidden @change="onFileChange">📷 拍照/上传</label>
          <div class="sample-row three">
            <div class="sample"><div class="sample-img">🏷️</div><div class="sample-label">拍到配料表</div></div>
            <div class="sample"><div class="sample-img">📊</div><div class="sample-label">拍到营养成分表</div></div>
            <div class="sample"><div class="sample-img">⚖️</div><div class="sample-label">拍到净含量/重量</div></div>
          </div>
          <div class="f-loading" v-show="loading">🥝 正在解读配料表…</div>
          <div v-html="resultHtml"></div>
        </div>
      </div>
    </div>
  </div>
</template>
