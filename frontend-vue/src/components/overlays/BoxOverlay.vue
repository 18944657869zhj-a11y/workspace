<script setup>
import { ref } from 'vue'
import { store, closeOverlay } from '../../store'
import { boxResultHtml } from '../../result-html'
import { recordUsage } from '../../usage'

const mood = ref('开心爽朗ing')
const resultHtml = ref('')

// 盲盒文案纯本地生成，不需要请求后端；仅把生成结果写入使用记录
const draw = () => {
  const html = boxResultHtml(mood.value)
  resultHtml.value = html
  recordUsage('blind_box', {
    title: `抽卡盲盒 · ${mood.value}`,
    summary: '今日幸运天菜已抽取，回看可查看完整盲盒结果',
    payload: { mood: mood.value, html },
  })
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.box }">
    <div class="feature-panel">
      <!-- 条件页 -->
      <div class="fstep" v-show="store.steps.box === 'main'">
        <div class="f-hero"><div class="f-back" @click="closeOverlay('box')">←</div><div class="f-title">抽卡盲盒</div><div class="hero-row"><div class="f-desc big">欢迎来到「抽象盲盒」，这是个隐秘的角落，我们一起来邪修今天的幸运天菜吧，hia hia hia.</div><div class="hero-art">🥝</div></div></div>
        <div class="f-body">
          <div class="meal-info-card">
            <div class="mi-title">盲盒条件</div>
            <div class="form-row"><span>😊 心情</span>
              <select v-model="mood"><option>开心爽朗ing</option><option>emo中</option><option>一般般</option></select>
            </div>
            <div class="form-row"><span>☀️ 太阳星座</span>
              <select><option value="">请选择</option><option>白羊座</option><option>狮子座</option><option>天秤座</option><option>双鱼座</option></select>
            </div>
            <div class="form-row"><span>🐲 生肖属相</span>
              <select><option value="">请选择</option><option>鼠</option><option>牛</option><option>虎</option><option>兔</option><option>龙</option><option>蛇</option><option>马</option><option>羊</option><option>猴</option><option>鸡</option><option>狗</option><option>猪</option></select>
            </div>
            <div class="form-row"><span>🎨 MBTI人格</span>
              <select><option value="">请选择</option><option>ENTJ</option><option>INFP</option><option>ESFJ</option><option>INTJ</option><option>ENFP</option><option>ISTP</option></select>
            </div>
          </div>
          <div class="box-note">盲盒提供的邪修玩法仅供娱乐，请勿作为科学的饮食指导方法，愿你每天开心！</div>
          <button class="btn btn-primary" style="margin-top:16px" @click="draw">抽盲盒菜单！</button>
          <div v-html="resultHtml"></div>
        </div>
      </div>
    </div>
  </div>
</template>
