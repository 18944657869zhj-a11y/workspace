<script setup>
import { computed, ref } from 'vue'
import { store, openOverlay } from '../../store'
import { generateWeeklyReport, trendSvgHtml } from '../../api'
import { recordUsage } from '../../usage'
import { toast } from '../../ui'

const points = computed(() => store.trend?.points || [])
const totalMeals = computed(() => store.trend?.total_meals ?? 0)
const weeklyVariety = computed(() => store.trend?.weekly_variety || { current: 0, target: 25 })
const xLabels = computed(() =>
  points.value.length ? points.value.map((p) => p.label) : ['D1', 'D2', 'D3', 'D4', 'D5', 'D6', 'D7']
)

const report = ref(null)
const reportLoading = ref(false)

const onGenerateReport = async () => {
  reportLoading.value = true
  const res = await generateWeeklyReport()
  reportLoading.value = false
  if (res?.code === 0) {
    report.value = res.data
    recordUsage('weekly_report', {
      title: '近 7 天营养周报',
      summary: String(res.data?.summary || '营养周报已生成').slice(0, 100),
      payload: { report: res.data },
    })
    toast('营养周报已生成')
  } else {
    toast(res?.message || '周报生成失败')
  }
}
</script>

<template>
  <div class="hero hero-tall">
    <div class="hero-back">🏠</div>
    <div class="hero-mascot">🥝</div>
    <div class="station-title">四季统计工作站</div>
  </div>
  <div class="body">
    <section class="card">
      <div class="card-title">🥗 四季 · 周记</div>
      <p class="muted">
        你近一周已保存 <b>{{ totalMeals }}</b> 次餐食记录，本周已打卡
        <b>{{ weeklyVariety.current }}/{{ weeklyVariety.target }}</b> 种食材。
      </p>
      <div class="btn-row" style="margin-top:10px">
        <button class="btn btn-primary half" @click="openOverlay('plan')">我的膳食方案</button>
        <button class="btn btn-dark half" :disabled="reportLoading" @click="onGenerateReport">
          {{ reportLoading ? '生成中...' : '生成营养周报' }}
        </button>
      </div>
    </section>

    <section class="card" v-if="report">
      <div class="card-title">📊 本周营养复盘</div>
      <p style="font-size:14px;line-height:1.7;margin:6px 0">{{ report.summary }}</p>
      <div v-if="report.over_items?.length" class="muted" style="color:#d93025">
        ⚠️ 偏高项：{{ report.over_items.join('、') }}
      </div>
      <div v-if="report.under_items?.length" class="muted" style="color:#e37400">
        💡 待补充：{{ report.under_items.join('、') }}
      </div>
      <ul style="margin:8px 0 0 18px;font-size:13px;line-height:1.7">
        <li v-for="(tip, idx) in report.next_week_tips" :key="idx">{{ tip }}</li>
      </ul>
    </section>

    <section class="card">
      <div class="card-title">🌈 四季 · 知己（近 7 天趋势）</div>
      <div class="chart-legend">快乐指数、均衡指数 ▾</div>
      <div class="chart" id="trend-chart">
        <div class="chart-grid">
          <div class="chart-line">
            <svg id="trend-svg" viewBox="0 0 300 160" preserveAspectRatio="none" v-html="trendSvgHtml(points)"></svg>
          </div>
          <div class="chart-x">
            <span v-for="(lb, i) in xLabels" :key="i">{{ lb }}</span>
          </div>
        </div>
        <div class="chart-legend bottom">
          <span class="lg lg-happy">● 快乐指数</span>
          <span class="lg lg-balance">● 均衡指数</span>
        </div>
      </div>
    </section>
  </div>
</template>
