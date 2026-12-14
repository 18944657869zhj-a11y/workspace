<script setup>
import { ref } from 'vue'
import { store, closeOverlay } from '../../store'
import { post, cookResultHtml } from '../../api'
import { useStepLoader } from '../../composables/useStepLoader'

const people = ref('2人')
const meal = ref('午餐')
const skill = ref('新手')
const skillModal = ref(false)
const loading = ref(false)
const resultHtml = ref('')

const { html: loaderHtml, run } = useStepLoader()

const SKILLS = {
  摊手: { quote: '我："厨房与我无关，开火就算成功。"<br>别指望我，外卖才是真爱。', dishes: '招牌菜：泡面、外卖、即食快餐' },
  新手: { quote: '我："我能安全地把食物做熟，"<br>味道还行，但时而担心咸淡和火候。', dishes: '招牌菜：番茄炒蛋、清蒸鱼、煮面荤素调味、拍黄瓜' },
  能手: { quote: '我："家常菜不在话下，"<br>偶尔还想挑战一下硬菜。', dishes: '招牌菜：红烧肉、糖醋排骨、水煮鱼、蒜蓉粉丝虾' },
  大师: { quote: '我："细节控一枚，"<br>追求色香味形俱佳。', dishes: '招牌菜：佛跳墙、松鼠桂鱼、文思豆腐、惠灵顿牛排' },
}
const skillKeys = ['摊手', '新手', '能手', '大师']
const skillQuote = () => SKILLS[skill.value].quote
const skillDishes = () => SKILLS[skill.value].dishes

const start = async () => {
  loading.value = true
  const steps = ['收集整理食材信息', '评估人数和场景需要', '分析营养和口味', '根据厨艺选菜', '制作菜谱', '交给饭搭子，即将呈现']
  const d = await post('/what-to-eat/recipes', { meal_type: meal.value, people_count: parseInt(people.value) })
  await new Promise((resolve) => run(steps, resolve))
  loading.value = false
  resultHtml.value = cookResultHtml(d.data, people.value)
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
          <div class="f-search"><input placeholder="输入食材名称，如：牛肉"><span>🔍</span></div>
          <div class="ing-category">
            <div class="ing-cat-title">🥣 谷薯类 <span>▴</span></div>
            <div class="ing-tags"><span>大米</span><span>面粉</span><span>面条</span><span>玉米</span><span>小米</span><span>糯米</span><span>米粉</span><span>米线</span><span>粿条</span></div>
          </div>
          <div class="ing-category">
            <div class="ing-cat-title">🥬 蔬果类 <span>▾</span></div>
            <div class="ing-tags"><span>番茄</span><span>黄瓜</span><span>胡萝卜</span><span>西兰花</span><span>菠菜</span><span>洋葱</span><span>土豆</span><span>青椒</span><span>茄子</span></div>
          </div>
          <div class="ing-category">
            <div class="ing-cat-title">🥩 肉蛋类 <span>▾</span></div>
            <div class="ing-tags"><span>鸡胸肉</span><span>鸡蛋</span><span>猪瘦肉</span><span>牛肉</span><span>羊肉</span><span>虾</span><span>草鱼</span><span>三文鱼</span></div>
          </div>
          <div class="ing-category">
            <div class="ing-cat-title">🥛 豆奶类 <span>▾</span></div>
            <div class="ing-tags"><span>豆腐</span><span>豆浆</span><span>黄豆</span><span>牛奶</span><span>酸奶</span><span>花生</span><span>核桃</span></div>
          </div>
          <div class="ing-category">
            <div class="ing-cat-title">🧂 调味配料 <span>▾</span></div>
            <div class="ing-tags"><span>大蒜</span><span>生姜</span><span>大葱</span><span>生抽</span><span>蚝油</span><span>盐</span><span>食用油</span></div>
          </div>
          <div class="f-footbtns"><button class="btn btn-dark half">上一步</button><button class="btn btn-primary half" @click="start">出菜单！</button></div>
          <div class="ticket-bar">饭票：使用1/可用 <b>3</b></div>
          <div class="f-loading" v-show="loading" v-html="loaderHtml"></div>
          <div v-html="resultHtml"></div>
        </div>
      </div>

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
