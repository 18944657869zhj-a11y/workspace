import { reactive } from 'vue'

// 轻量全局提示：给「占位按钮」和「离线降级」一个可见反馈，替代阻塞式 alert
export const ui = reactive({ toast: '' })

let timer = null
export function toast(msg) {
  ui.toast = msg
  clearTimeout(timer)
  timer = setTimeout(() => { ui.toast = '' }, 1800)
}
