<script setup>
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import mermaid from 'mermaid'
import { nextTick, onMounted, ref, watch } from 'vue'

const props = defineProps({
  text: { type: String, default: '' },
  live: { type: Boolean, default: false },
})

const root = ref(null)
let seq = 0

marked.setOptions({ breaks: true, gfm: true })
mermaid.initialize({
  startOnLoad: false,
  theme: 'neutral',
  securityLevel: 'strict',
  fontFamily: '"Microsoft YaHei","PingFang SC",sans-serif',
})

const html = () => DOMPurify.sanitize(marked.parse(props.text || ''))

const drawMermaid = async () => {
  if (props.live || !root.value) return
  const blocks = [...root.value.querySelectorAll('code.language-mermaid')]
  for (const code of blocks) {
    const source = code.textContent || ''
    const host = code.parentElement
    if (!host || !source.trim()) continue
    try {
      const id = `asst-mmd-${Date.now()}-${seq++}`
      const { svg } = await mermaid.render(id, source)
      const wrap = document.createElement('div')
      wrap.className = 'asst-mermaid'
      wrap.innerHTML = svg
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
  root.value.innerHTML = html()
  wrapTables()
  await nextTick()
  await drawMermaid()
}

onMounted(render)
watch(() => [props.text, props.live], render)
</script>

<template>
  <div ref="root" class="asst-md"></div>
</template>
