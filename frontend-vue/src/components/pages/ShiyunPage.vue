<script setup>
import { weekDays } from '../../api'
import { openOverlay } from '../../store'

const days = weekDays()
</script>

<template>
  <div class="hero hero-tall">
    <div class="hero-back">🏠</div>
    <div class="week-cal">
      <div class="cal-title">2026年12月 ▾</div>
      <div class="cal-days">
        <div class="cal-day" :class="{ selected: d.selected }" v-for="(d, i) in days" :key="i">
          <span class="wd">{{ d.wd }}</span><span class="num">{{ d.num }}</span>
        </div>
      </div>
    </div>
  </div>
  <div class="body">
    <section class="card">
      <div class="shiyun-date">2026-12-13 星期日</div>
      <div class="shiyun-art">🍵</div>
      <div class="shiyun-lunar">2026.12.13 农历冬月初五</div>
      <div class="shiyun-quote">是日食韵：那心太软温柔的甜蜜，我的爱藏在酒酿子里 ——《雪花飘》</div>
      <div class="shiyun-body"><b>【酒酿】</b> 大雪过后，冬月初，缸里的糯米刚发透。酒酿这东西，古时叫「醴」，仪狄造「旨酒」献大禹，汉代技术已熟，宋代工艺定了型。真正能摁住的，还是「醴」字一笔。</div>
    </section>
    <section class="card">
      <div class="card-title">问问膳食指南</div>
      <div class="kn-entry">基于《中国居民膳食指南（2022）》检索作答，回答下方直接给原文出处。</div>
      <button class="btn btn-primary" style="margin-top:12px" @click="openOverlay('assistant', 'guide')">去提问</button>
    </section>
  </div>
</template>
