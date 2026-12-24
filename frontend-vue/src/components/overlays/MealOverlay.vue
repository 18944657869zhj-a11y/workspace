<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { store, closeOverlay, MEAL_LABEL } from '../../store'
import { analyzeManual, recognize, saveMeal, guessMealType, localDate } from '../../api'
import { rzFoodsHtml, rzSummaryHtml } from '../../result-html'
import { recordUsage } from '../../usage'
import { toast } from '../../ui'

const rzStep = ref('photo')
const loading = ref(false)
const result = ref(null)
const uploadedFiles = ref([])
const previewUrls = ref([])
const submitLabel = ref('复制相同一餐')
// 餐次：从日记点进来就锁定那一餐
const mealType = ref(guessMealType())
const peopleCount = ref(1)
const today = localDate()

// ---- 无图直接填：用户自己填的这条餐 ----
const UNITS = ['份', '个', '碗', '盘', '杯']
const manualFoods = ref([])
const manualMode = ref(false)
const showFoodForm = ref(false)
const foodForm = ref({ name: '', quantity: '1', unit: '份', weight_g: '', ingredients: '' })
const formError = ref('')

// 识别要 20-30 秒，用分阶段文案 + 计时让用户知道还在跑
const LOADING_TIPS = [
  '正在识别图中有哪些食材…',
  '正在匹配食材库…',
  '正在换算营养成分…',
  '正在生成膳食点评…',
]
const elapsed = ref(0)
let timer = null
const loadingTip = computed(() => LOADING_TIPS[Math.min(Math.floor(elapsed.value / 6), LOADING_TIPS.length - 1)])

const startTimer = () => {
  elapsed.value = 0
  timer = setInterval(() => { elapsed.value += 1 }, 1000)
}
const stopTimer = () => {
  if (timer) clearInterval(timer)
  timer = null
}
onUnmounted(stopTimer)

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
      mealType.value = store.steps.meal || guessMealType()
      peopleCount.value = 1
      manualFoods.value = []
      manualMode.value = false
      showFoodForm.value = false
      formError.value = ''
    }
  }
)

const onFileChange = (e) => {
  uploadedFiles.value = Array.from(e.target.files)
  previewUrls.value = uploadedFiles.value.map((f) => URL.createObjectURL(f))
  submitLabel.value = '提交分析'
}

const recordMealResult = (rec, method) => {
  if (!rec) return
  const foods = rec.foods || []
  const kcal = Math.round(rec.summary?.calories || 0)
  recordUsage('meal_recognize', {
    title: `${MEAL_LABEL[mealType.value] || '一餐'} · 识别 ${foods.length} 种食物`,
    summary: `${kcal} kcal · 膳食指数 ${rec.balance_score ?? '-'}/10 · 快乐指数 ${rec.happiness_index ?? '-'}/10`,
    payload: { meal_type: mealType.value, method, result: rec },
  })
}

const submitUpload = async () => {
  if (!uploadedFiles.value.length) return
  manualMode.value = false
  rzStep.value = 'result'
  loading.value = true
  startTimer()
  try {
    result.value = await recognize(uploadedFiles.value[0], mealType.value)
    recordMealResult(result.value, 'photo')
  } catch (e) {
    toast(e.message || '识别失败，请重试')
    rzStep.value = 'photo'
  } finally {
    stopTimer()
    loading.value = false
  }
}

// 无图直接填：不再拿假数据糊弄，进手填页，填完由后端做真实换算
const noImg = () => {
  rzStep.value = 'manual'
}

const openFoodForm = () => {
  foodForm.value = { name: '', quantity: '1', unit: '份', weight_g: '', ingredients: '' }
  formError.value = ''
  showFoodForm.value = true
}

const addFood = () => {
  const f = foodForm.value
  const weight = Number(f.weight_g)
  if (!f.name.trim()) {
    formError.value = '请填写食品名称'
    return
  }
  if (!weight || weight <= 0) {
    formError.value = '总分量要填大于 0 的克重'
    return
  }
  manualFoods.value.push({
    name: f.name.trim(),
    quantity: (f.quantity || '').trim(),
    unit: f.unit,
    weight_g: weight,
    ingredients: (f.ingredients || '').trim(),
  })
  showFoodForm.value = false
}

const removeFood = (i) => manualFoods.value.splice(i, 1)

const submitManual = async () => {
  if (!manualFoods.value.length) return
  manualMode.value = true
  rzStep.value = 'result'
  loading.value = true
  startTimer()
  try {
    result.value = await analyzeManual(manualFoods.value, mealType.value, peopleCount.value)
    recordMealResult(result.value, 'manual')
  } catch (e) {
    toast(e.message || '分析失败，请重试')
    rzStep.value = 'manual'
  } finally {
    stopTimer()
    loading.value = false
  }
}

const save = async () => {
  if (!result.value) return closeOverlay('meal')
  try {
    await saveMeal(result.value, mealType.value)
  } catch (e) {
    return toast(e.message || '保存失败，请重试')
  }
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
        <div class="mi-pickers" style="margin-bottom: 12px">
          <div class="mi-picker">
            <span>🍽</span>
            <b>{{ MEAL_LABEL[mealType] }}</b>
          </div>
        </div>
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

      <!-- 步骤 2：无图直接填（手填 → 提交分析） -->
      <div class="rz-step" v-show="rzStep === 'manual'">
        <div class="rz-back" @click="rzStep = 'photo'">←</div>
        <div class="rz-title">识别结果</div>

        <div class="card">
          <div class="card-title">用餐信息</div>
          <div class="mi-pickers">
            <div class="mi-picker">
              <span>🍽</span>
              <b>{{ MEAL_LABEL[mealType] }}</b>
            </div>
            <div class="mi-picker"><span>📅</span><b>{{ today }}</b></div>
            <div class="mi-picker">
              <span>👥</span>
              <select v-model.number="peopleCount">
                <option v-for="n in 4" :key="n" :value="n">{{ n }}人</option>
              </select>
              <i>▾</i>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="mf-head">
            <div class="card-title">食物信息</div>
            <button class="mf-add" @click="openFoodForm">＋ 添加食物</button>
          </div>
          <div class="mf-empty" v-if="!manualFoods.length">
            还没有食物，点「添加食物」填上名称和分量，再来提交分析。
          </div>
          <div class="mf-row" v-for="(f, i) in manualFoods" :key="i">
            <div>
              <div class="mf-name">{{ f.name }}</div>
              <div class="mf-sub">
                {{ f.quantity }}{{ f.unit }} · {{ f.weight_g }}g<template v-if="f.ingredients"> · {{ f.ingredients }}</template>
              </div>
            </div>
            <span class="mf-del" @click="removeFood(i)">✕</span>
          </div>
        </div>

        <div class="rz-actions bottom">
          <button class="btn btn-dark half" @click="rzStep = 'photo'">返回拍照</button>
          <button class="btn btn-primary half" :disabled="!manualFoods.length" @click="submitManual">提交分析</button>
        </div>
      </div>

      <!-- 步骤 3：识别结果 -->
      <div class="rz-step" v-show="rzStep === 'result'">
        <div class="rz-back" @click="rzStep = manualMode ? 'manual' : 'photo'">←</div>
        <div class="rz-title">识别结果 · {{ MEAL_LABEL[mealType] }}</div>
        <div class="rz-loading" v-show="loading">
          <div>🥝 {{ manualMode ? '正在匹配食材库并换算营养…' : loadingTip }}</div>
          <div class="rz-loading-sub" v-if="manualMode">正在按食材库换算营养，通常 1 秒内完成</div>
          <div class="rz-loading-sub" v-else>已用 {{ elapsed }} 秒 · 通常需要 10-30 秒，请不要关闭页面</div>
        </div>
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
            <button class="btn btn-dark half" @click="rzStep = manualMode ? 'manual' : 'photo'">{{ manualMode ? '返回手填' : '重新拍摄' }}</button>
            <button class="btn btn-primary half" @click="save">保存并记一餐</button>
          </div>
        </div>
      </div>

      <!-- 新增食物：一条手填 -->
      <div class="mf-mask" v-if="showFoodForm" @click.self="showFoodForm = false">
        <div class="mf-sheet">
          <div class="mf-sheet-head">
            <span>新增食物信息</span>
            <span class="mf-close" @click="showFoodForm = false">✕</span>
          </div>
          <div class="mf-field">
            <label>食品名称</label>
            <input v-model="foodForm.name" placeholder="请输入食品名称" maxlength="50">
          </div>
          <div class="mf-field">
            <label>数量</label>
            <input v-model="foodForm.quantity" placeholder="请输入数量" maxlength="20">
            <select v-model="foodForm.unit">
              <option v-for="u in UNITS" :key="u" :value="u">{{ u }}</option>
            </select>
          </div>
          <div class="mf-field">
            <label>总分量(g)</label>
            <input v-model="foodForm.weight_g" type="number" min="1" placeholder="请输入总分量数值">
          </div>
          <div class="mf-field top">
            <label>主要食材</label>
            <textarea v-model="foodForm.ingredients" rows="3" placeholder="多个用顿号分隔，如：番茄、鸡蛋"></textarea>
          </div>
          <div class="mf-tip">填了主要食材会按食材均摊克重换算营养；不填则按食品名称匹配食材库。</div>
          <div class="mf-err" v-if="formError">{{ formError }}</div>
          <div class="mf-sheet-actions">
            <button class="btn btn-dark half" @click="showFoodForm = false">取消</button>
            <button class="btn btn-primary half" @click="addFood">新增</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
