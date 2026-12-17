<script setup>
import { ref, watch } from 'vue'
import { store, closeOverlay, setStep } from '../../store'
import { streamPost } from '../../api'
import { toast } from '../../ui'
import { useStepLoader } from '../../composables/useStepLoader'
import RecipeResult from '../RecipeResult.vue'

const people = ref('2人')
const meal = ref('午餐')
const skill = ref('新手')
const skillModal = ref(false)
const loading = ref(false)
const draft = ref('')
// 一段对话一个 thread_id：同一 thread 下的追问，后端会把上一版菜单一起带上
const threadId = ref('')

// 食材选择：点击分类里的食材 → 变成标签进入搜索框区域
const searchText = ref('')
const selected = ref([])
const collapsed = ref([])

// 从冰箱备菜单进入时只预填普通食材；剩菜和过期物品已在冰箱侧分流
watch(() => store.overlays.cook, (open) => {
  if (!open || !store.cookPrefill?.length) return
  selected.value = [...new Set(store.cookPrefill)]
  store.cookPrefill = []
})

const ING_CATEGORIES = [
  { title: '🥣 谷薯类', items: ['大米', '面粉', '面条', '玉米', '小米', '糯米', '米粉', '米线', '粿条'] },
  { title: '🥬 蔬果类', items: ['番茄', '黄瓜', '胡萝卜', '西兰花', '菠菜', '洋葱', '土豆', '青椒', '茄子'] },
  { title: '🥩 肉蛋类', items: ['鸡胸肉', '鸡蛋', '猪瘦肉', '牛肉', '羊肉', '虾', '草鱼', '三文鱼'] },
  { title: '🥛 豆奶类', items: ['豆腐', '豆浆', '黄豆', '牛奶', '酸奶', '花生', '核桃'] },
  { title: '🧂 调味配料', items: ['大蒜', '生姜', '大葱', '生抽', '蚝油', '盐', '食用油'] },
]

const toggleIng = (name) => {
  const i = selected.value.indexOf(name)
  if (i >= 0) selected.value.splice(i, 1)
  else selected.value.push(name)
}
const isCollapsed = (title) => collapsed.value.includes(title)
const toggleCat = (title) => {
  const i = collapsed.value.indexOf(title)
  if (i >= 0) collapsed.value.splice(i, 1)
  else collapsed.value.push(title)
}
// 搜索框输入时对食材做即时过滤
const matchIng = (name) => {
  const kw = searchText.value.trim()
  return !kw || name.includes(kw)
}

const { html: loaderHtml, stage, finish, reset } = useStepLoader()

const SKILLS = {
  摊手: { quote: '我："厨房与我无关，开火就算成功。"<br>别指望我，外卖才是真爱。', dishes: '招牌菜：泡面、外卖、即食快餐' },
  新手: { quote: '我："我能安全地把食物做熟，"<br>味道还行，但时而担心咸淡和火候。', dishes: '招牌菜：番茄炒蛋、清蒸鱼、煮面荤素调味、拍黄瓜' },
  能手: { quote: '我："家常菜不在话下，"<br>偶尔还想挑战一下硬菜。', dishes: '招牌菜：红烧肉、糖醋排骨、水煮鱼、蒜蓉粉丝虾' },
  大师: { quote: '我："细节控一枚，"<br>追求色香味形俱佳。', dishes: '招牌菜：佛跳墙、松鼠桂鱼、文思豆腐、惠灵顿牛排' },
}
const skillKeys = ['摊手', '新手', '能手', '大师']
const skillQuote = () => SKILLS[skill.value].quote
const skillDishes = () => SKILLS[skill.value].dishes

// 出菜单与追问共用，区别只在 followup 是否为空
const runStream = async (followupText = '') => {
  const body = new FormData()
  body.append('meal_type', meal.value)
  body.append('people_count', parseInt(people.value))
  body.append('ingredients', selected.value.join('、'))
  body.append('skill', skill.value)
  body.append('mode', 'cook')
  body.append('dishes', 2)
  body.append('thread_id', threadId.value)
  if (followupText) body.append('followup', followupText)
  let streaming = false
  const streamed = await streamPost('/what-to-eat/recipes/stream', body, (ev) => {
    if (ev.type === 'stage') stage(ev.name)
    else if (ev.type === 'delta') {
      draft.value += ev.text
      // 第一个字到达就切到结果页，与「吃什么呢」走同一个结果界面
      if (!streaming) {
        streaming = true
        loading.value = false
        setStep('cook', 'result')
      }
    } else if (ev.type === 'error') toast(ev.message || '生成失败，请重试')
  })
  finish()
  loading.value = false
  return streamed && streaming
}

const start = async () => {
  if (!selected.value.length) {
    toast('请先在上方选择至少一种食材')
    return
  }
  threadId.value = crypto.randomUUID?.() || String(Date.now())
  reset()
  loading.value = true
  draft.value = ''
  const ok = await runStream()
  if (!ok) toast('菜单生成失败，请稍后重试')
}

// 追问：同一 thread 下继续，后端会带着上一版菜单改，卡片整版重画
const askMore = async (question) => {
  if (!question) return
  reset()
  loading.value = true
  draft.value = ''
  const ok = await runStream(question)
  if (!ok) toast('追问失败，请稍后重试')
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.cook }">
    <div class="feature-panel">
      <!-- 主页 -->
      <div class="fstep" v-show="store.steps.cook === 'main'">
        <div class="f-hero"><div class="f-back" @click="closeOverlay('cook')">←</div><div class="f-title">烹饪助手</div><div class="hero-row"><div class="f-desc big">Hello，大厨，选择你想使用的食材吧，确认用餐人数和菜品数后，一切都交给我！</div><div class="hero-art">🥝👨‍🍳</div></div></div>
        <div class="f-body">
          <div class="meal-info-card"><div class="mi-title">用餐信息</div><div class="mi-pickers three">
            <div class="mi-picker"><span>🍷</span><select v-model="people"><option>1人</option><option>2人</option><option>3人</option></select><i>▾</i></div>
            <div class="mi-picker"><span>🍚</span><select v-model="meal"><option>早餐</option><option>午餐</option><option>晚餐</option></select><i>▾</i></div>
            <div class="mi-picker" @click="skillModal = true"><span>👨‍🍳</span><b>{{ skill }}</b><i>▾</i></div>
          </div></div>
          <div class="f-search wrap">
            <span class="sel-chip" v-for="s in selected" :key="s">{{ s }}<i @click.stop="toggleIng(s)">×</i></span>
            <input v-model="searchText" placeholder="点下方食材，或输入名称筛选">
            <span>🔍</span>
          </div>
          <div class="ing-category" v-for="cat in ING_CATEGORIES" :key="cat.title">
            <div class="ing-cat-title" @click="toggleCat(cat.title)">
              {{ cat.title }} <span>{{ isCollapsed(cat.title) ? '▾' : '▴' }}</span>
            </div>
            <div class="ing-tags" v-show="!isCollapsed(cat.title)">
              <span
                v-for="ing in cat.items"
                :key="ing"
                v-show="matchIng(ing)"
                :class="{ on: selected.includes(ing) }"
                @click="toggleIng(ing)"
              >{{ ing }}</span>
            </div>
          </div>
          <div class="f-footbtns"><button class="btn btn-dark half" @click="closeOverlay('cook')">上一步</button><button class="btn btn-primary half" @click="start">出菜单！</button></div>
          <div class="ticket-bar">饭票：使用1/可用 <b>3</b></div>
          <div class="f-loading" v-show="loading" v-html="loaderHtml"></div>
        </div>
      </div>

      <!-- 结果：与「吃什么呢」同一套卡片界面 -->
      <RecipeResult
        v-show="store.steps.cook === 'result'"
        title="大厨菜单"
        :text="draft"
        :loading="loading"
        :meal-type="meal"
        mode="cook"
        @back="setStep('cook', 'main')"
        @ask="askMore"
      />

      <!-- 厨艺等级弹窗 -->
      <div class="modal" v-show="skillModal">
        <div class="modal-card">
          <div class="modal-close" @click="skillModal = false">×</div>
          <div class="modal-art">🍲🐟</div>
          <div class="modal-title">{{ skill }}</div>
          <div class="modal-quote" v-html="skillQuote()"></div>
          <div class="modal-dishes">{{ skillDishes() }}</div>
          <div class="skill-options">
            <span v-for="k in skillKeys" :key="k" :class="{ on: skill === k }" @click="skill = k">{{ k }}</span>
          </div>
          <button class="btn btn-dark" @click="skillModal = false">确定</button>
        </div>
      </div>
    </div>
  </div>
</template>
