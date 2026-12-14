<script setup>
import { ref, watch } from 'vue'
import { store, closeOverlay } from '../../store'
import { recognize, saveMeal, mockRecognize, rzFoodsHtml, rzSummaryHtml } from '../../api'

const rzStep = ref('photo')
const loading = ref(false)
const result = ref(null)
const uploadedFiles = ref([])
const previewUrls = ref([])
const submitLabel = ref('复制相同一餐')

// 每次打开 overlay 时重置到拍照步骤、清空结果
watch(
  () => store.overlays.meal,
  (open) => {
    if (open) {
      rzStep.value = 'photo'
      result.value = null
      loading.value = false
      uploadedFiles.value = []
      previewUrls.value = []
      submitLabel.value = '复制相同一餐'
    }
  }
)

const onFileChange = (e) => {
  uploadedFiles.value = Array.from(e.target.files)
  previewUrls.value = uploadedFiles.value.map((f) => URL.createObjectURL(f))
  submitLabel.value = '提交分析'
}

const submitUpload = async () => {
  if (!uploadedFiles.value.length) return
  rzStep.value = 'result'
  loading.value = true
  result.value = await recognize(uploadedFiles.value[0])
  loading.value = false
}

const noImg = () => {
  rzStep.value = 'result'
  loading.value = true
  setTimeout(() => {
    result.value = mockRecognize()
    loading.value = false
  }, 600)
}

const save = async () => {
  if (!result.value) return closeOverlay('meal')
  await saveMeal(result.value)
  closeOverlay('meal')
}
</script>

<template>
  <div class="overlay" :class="{ open: store.overlays.meal }">
    <div class="meal-panel">
      <!-- 步骤 1：拍照上传 -->
      <div class="rz-step" v-show="rzStep === 'photo'">
        <div class="rz-back" @click="closeOverlay('meal')">←</div>
        <div class="rz-hero">
          <div class="rz-hint">可以拍摄/上传同一餐的最多10张照片哦。支持食物图、点菜小票、收集订单截图哦！</div>
          <div class="rz-mascot">🥝</div>
        </div>
        <div class="rz-section-title">拍照识图</div>
        <label class="upload-box">
          <input type="file" accept="image/*" hidden @change="onFileChange">
          <div class="upload-icon">📷</div>
          <div class="upload-text">拍照 / 上传</div>
        </label>
        <div class="preview-grid">
          <img v-for="(u, i) in previewUrls" :key="i" :src="u" alt="">
        </div>
        <div class="rz-actions bottom">
          <button class="btn btn-dark half" @click="noImg">无图，直接填</button>
          <button class="btn btn-primary half" :disabled="!uploadedFiles.length" @click="submitUpload">{{ submitLabel }}</button>
        </div>
      </div>

      <!-- 步骤 2：识别结果 -->
      <div class="rz-step" v-show="rzStep === 'result'">
        <div class="rz-back" @click="rzStep = 'photo'">←</div>
        <div class="rz-title">识别结果</div>
        <div class="rz-loading" v-show="loading">🥝 AI 分析中，请稍候…</div>
        <div v-if="result">
          <div class="rz-indices">
            <div class="index-card balance"><div class="index-label">膳食指数</div><div class="index-value"><b>{{ result.balance_score }}</b>/10</div></div>
            <div class="index-card happy"><div class="index-label">快乐指数</div><div class="index-value"><b>{{ result.happiness_index }}</b>/10</div></div>
          </div>
          <div class="card" v-html="rzFoodsHtml(result)"></div>
          <div class="card" v-html="rzSummaryHtml(result)"></div>
          <div class="card comment"><div class="card-title">膳食点评</div><p>{{ result.comment }}</p></div>
          <div class="disclaimer">以上内容为 AI 识别信息，仅供参考</div>
          <div class="rz-actions">
            <button class="btn btn-dark half" @click="rzStep = 'photo'">重新拍摄</button>
            <button class="btn btn-primary half" @click="save">保存并记一餐</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
