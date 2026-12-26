<script setup>
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue'

const props = defineProps({
  text: { type: String, default: '' },
  live: { type: Boolean, default: false },
})

const root = ref(null)
const zoomBody = ref(null)
const zoomSvg = ref('')
let seq = 0

marked.setOptions({ breaks: true, gfm: true })

// mermaid 体积较大：只有真正出现图表代码块时才按需加载，避免拖慢首屏
let mermaidPromise = null
const getMermaid = () => {
  if (!mermaidPromise) {
    mermaidPromise = import('mermaid')
      .then((mod) => {
        const mermaid = mod.default || mod
        mermaid.initialize({
          startOnLoad: false,
          theme: 'neutral',
          securityLevel: 'strict',
          fontFamily: '"Microsoft YaHei","PingFang SC",sans-serif',
          themeVariables: { fontSize: '16px' },
        })
        return mermaid
      })
      .catch((err) => {
        // 加载失败时重置，后续消息还能再试一次
        mermaidPromise = null
        throw err
      })
  }
  return mermaidPromise
}

const html = () => DOMPurify.sanitize(marked.parse(props.text || ''))

const closeZoom = () => {
  zoomSvg.value = ''
}

const openZoom = async (svg) => {
  zoomSvg.value = svg
  await nextTick()
  const el = zoomBody.value?.querySelector('svg')
  if (!el) return
  const label = el.querySelector('text')
  const font = label ? parseFloat(getComputedStyle(label).fontSize) || 12 : 12
  const base = el.viewBox?.baseVal?.width || el.getBoundingClientRect().width || 800
  el.style.width = `${Math.round(base * Math.max(1.25, 16 / font))}px`
}

const onZoomKey = (event) => {
  if (event.key === 'Escape') closeZoom()
}

const drawMermaid = async () => {
  if (props.live || !root.value) return
  const blocks = [...root.value.querySelectorAll('code.language-mermaid')]
  if (!blocks.length) return
  const pending = []
  for (const code of blocks) {
    const source = code.textContent || ''
    const host = code.parentElement
    if (!host || !source.trim()) continue
    // 临期甘特图日期轴会重复同一天，表格已经写清剩余天数
    if (/^\s*gantt\b/.test(source)) {
      const prev = host.previousElementSibling
      host.remove()
      if (prev && /^H[1-6]$/.test(prev.tagName)) prev.remove()
      continue
    }
    pending.push({ host, source })
  }
  if (!pending.length) return
  let mermaid
  try {
    mermaid = await getMermaid()
  } catch {
    // 图表库加载失败时保留原始代码块
    return
  }
  for (const { host, source } of pending) {
    try {
      const id = `asst-mmd-${Date.now()}-${seq++}`
      const { svg } = await mermaid.render(id, source)
      const wrap = document.createElement('div')
      wrap.className = 'asst-mermaid'
      wrap.title = '点击放大查看'
      wrap.setAttribute('role', 'button')
      wrap.tabIndex = 0
      wrap.innerHTML = svg
      const open = () => {
        openZoom(svg)
      }
      wrap.addEventListener('click', open)
      wrap.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          open()
        }
      })
      host.replaceWith(wrap)
    } catch {
      // 语法不完整或非法时保留代码块
    }
  }
}

const wrapTables = () => {
  if (!root.value) return
  for (const table of [...root.value.querySelectorAll('table')]) {
    if (table.parentElement?.classList.contains('asst-table-wrap')) continue
    const wrap = document.createElement('div')
    wrap.className = 'asst-table-wrap'
    table.replaceWith(wrap)
    wrap.appendChild(table)
  }
}

const render = async () => {
  if (!root.value) return
  closeZoom()
  root.value.innerHTML = html()
  wrapTables()
  await nextTick()
  await drawMermaid()
}

onMounted(() => {
  window.addEventListener('keydown', onZoomKey)
  render()
})
onUnmounted(() => window.removeEventListener('keydown', onZoomKey))
watch(() => [props.text, props.live], render)
</script>

<template>
  <div ref="root" class="asst-md"></div>
  <Teleport to="body">
    <div v-if="zoomSvg" class="asst-mermaid-zoom" @click="closeZoom">
      <button type="button" class="asst-mermaid-zoom-close" aria-label="关闭放大图" @click="closeZoom">×</button>
      <div ref="zoomBody" class="asst-mermaid-zoom-body" @click.stop v-html="zoomSvg"></div>
    </div>
  </Teleport>
</template>
