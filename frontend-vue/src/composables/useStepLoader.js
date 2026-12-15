import { ref } from 'vue'

// 真实进度条：由后端 stage 事件驱动，上一步真做完才会点亮下一步
export function useStepLoader() {
  const html = ref('')
  const steps = ref([])

  const render = () => {
    html.value = steps.value
      .map((s) => `<div class="sl-item ${s.state}">${s.state === 'done' ? '✓' : '➤'} ${s.text}</div>`)
      .join('')
  }
  const stage = (text) => {
    steps.value = steps.value.map((s) => ({ ...s, state: 'done' }))
    steps.value.push({ text, state: 'active' })
    render()
  }
  const finish = () => {
    steps.value = steps.value.map((s) => ({ ...s, state: 'done' }))
    render()
  }
  const reset = () => {
    steps.value = []
    render()
  }

  return { html, stage, finish, reset }
}
