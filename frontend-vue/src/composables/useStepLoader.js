import { ref } from 'vue'

// 分步 loading：逐项打勾（原 app.js runStepLoader 的响应式版本）
export function useStepLoader() {
  const html = ref('')
  let timer = null
  const run = (steps, done) => {
    let i = 0
    const render = () => {
      html.value = steps
        .map((s, idx) => `<div class="sl-item ${idx < i ? 'done' : idx === i ? 'active' : ''}">${idx < i ? '✓' : idx === i ? '➤' : '···'} ${s}</div>`)
        .join('')
    }
    render()
    timer = setInterval(() => {
      i++
      render()
      if (i >= steps.length) {
        clearInterval(timer)
        setTimeout(done, 400)
      }
    }, 700)
  }
  return { html, run }
}
