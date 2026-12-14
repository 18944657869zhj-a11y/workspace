<script setup>
import { computed } from 'vue'
import { trendSvgHtml } from '../../api'

const trendInner = computed(() => trendSvgHtml())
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
      <p class="muted">你近一周已保存 <b>0</b> 次餐食记录，满10次即可获取一周分析。</p>
      <div class="btn-row">
        <button class="btn btn-primary half">我的定制信息</button>
        <button class="btn btn-dark half">我的饮食记录</button>
      </div>
    </section>
    <section class="card">
      <div class="card-title">🌈 四季 · 知己</div>
      <div class="chart-legend">快乐指数、均衡指数 ▾</div>
      <div class="chart" id="trend-chart">
        <div class="chart-grid">
          <div class="chart-line"><svg id="trend-svg" viewBox="0 0 300 160" preserveAspectRatio="none" v-html="trendInner"></svg></div>
          <div class="chart-x"><span>12/7</span><span>12/8</span><span>12/9</span><span>12/10</span><span>12/11</span><span>12/12</span><span>12/13</span></div>
        </div>
        <div class="chart-legend bottom"><span class="lg lg-happy">● 快乐指数</span><span class="lg lg-balance">● 均衡指数</span></div>
      </div>
    </section>
  </div>
</template>
