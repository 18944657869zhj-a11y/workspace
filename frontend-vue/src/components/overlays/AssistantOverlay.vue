<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { store, closeOverlay } from '../../store'
import { askAssistant } from '../../api'
import { toast } from '../../ui'

// 技能栏可强制指定 intent；默认走统一对话由后端路由
const SKILLS = [
  {
    key: 'auto',
    icon: '💬',
    name: '智能对话',
    hint: '膳食指南、冰箱临期、能不能问医生——直接说就行',
    placeholder: '比如：每天吃多少盐？冰箱有什么快过期？',
    presets: ['每天吃多少盐合适？', '冰箱里有什么临期的？', '孩子早餐怎么搭配？'],
    intent: null,
  },
  {
    key: 'guide',
    icon: '📖',
    name: '膳食指南',
    hint: '依据《中国居民膳食指南（2022）》检索作答，答案下附原文出处',
    placeholder: '比如：每天吃多少盐合适？',
    presets: ['每天吃多少盐合适？', '每天要喝多少水？', '孩子早餐怎么搭配？'],
    intent: 'guide',
  },
  {
    key: 'fridge_status',
    icon: '🧊',
    name: '冰箱临期',
    hint: '查看你冰箱里临期与过期物品摘要',
    placeholder: '问问冰箱临期情况',
    presets: ['冰箱里有什么快过期？'],
    intent: 'fridge_status',
  },
]

const activeKey = ref(SKILLS[0].key)
const active = computed(() => SKILLS.find((s) => s.key === activeKey.value) || SKILLS[0])
const messages = ref([])
const question = ref('')
const loading = ref(false)
const scroller = ref(null)

const scrollToEnd = async () => {
  await nextTick()
  if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
}

const reset = (key = activeKey.value) => {
  activeKey.value = key
  messages.value = [{ role: 'bot', text: '你好，我是青小橙。想了解什么，直接问我就行。' }]
  scrollToEnd()
}

watch(
  () => store.overlays.assistant,
  (open) => {
    if (!open) return
    const preset = SKILLS.find((s) => s.key === store.steps.assistant)
    reset(preset ? preset.key : activeKey.value)
  }
)

const ask = async (preset) => {
  const q = (preset ?? question.value).trim()
  if (q.length < 2) return toast('先输入一个问题')
  question.value = ''
  messages.value.push({ role: 'user', text: q })
  const pending = { role: 'bot', text: '', loading: true }
  messages.value.push(pending)
  loading.value = true
  scrollToEnd()

  const r = await askAssistant(q, active.value.intent)
  pending.loading = false
  if (r?.offline) {
    pending.text = r.answer || '助手暂不可用'
  } else {
    pending.text = r.answer || '没得到有效回答'
    pending.sources = r.sources || []
    pending.intent = r.intent
  }
  loading.value = false
  scrollToEnd()
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.assistant }">
    <div class="feature-panel">
      <div class="f-hero">
        <div class="f-back" @click="closeOverlay('assistant')">←</div>
        <div class="f-title">健康 AI 助手</div>
        <div class="hero-row">
          <div class="f-desc big">{{ active.hint }}</div>
          <div class="hero-art">🥝💬</div>
        </div>
      </div>

      <div class="f-body asst-body">
        <div class="asst-skills">
          <span
            v-for="sk in SKILLS"
            :key="sk.key"
            class="asst-skill"
            :class="{ on: sk.key === activeKey }"
            @click="reset(sk.key)"
          >{{ sk.icon }} {{ sk.name }}</span>
        </div>

        <div class="asst-list" ref="scroller">
          <div class="asst-msg" :class="m.role" v-for="(m, i) in messages" :key="i">
            <div class="asst-avatar">{{ m.role === 'bot' ? '🥝' : '我' }}</div>
            <div class="asst-bubble">
              <div v-if="m.loading" class="asst-typing">正在想…</div>
              <template v-else>
                <div class="asst-text">{{ m.text }}</div>
                <div v-if="m.sources?.length" class="asst-sources">
                  <div v-for="(s, si) in m.sources" :key="si" class="asst-source">
                    [{{ s.ref || si + 1 }}] {{ s.source }} · {{ s.section }}
                  </div>
                </div>
              </template>
            </div>
          </div>
        </div>

        <div class="asst-presets">
          <button v-for="p in active.presets" :key="p" type="button" class="asst-preset" :disabled="loading" @click="ask(p)">{{ p }}</button>
        </div>
        <div class="asst-input">
          <input v-model="question" :placeholder="active.placeholder" :disabled="loading" @keyup.enter="ask()">
          <button class="btn btn-primary" :disabled="loading" @click="ask()">发送</button>
        </div>
      </div>
    </div>
  </div>
</template>
