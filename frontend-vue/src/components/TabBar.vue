<script setup>
import { store, switchTab, openOverlay } from '../store'
</script>

<template>
  <nav class="tabbar">
    <div class="tab" :class="{ active: store.activeTab === 'home' }" @click="switchTab('home')"><span class="tab-label">三餐</span></div>
    <div class="tab" :class="{ active: store.activeTab === 'record' }" @click="switchTab('record')"><span class="tab-label">四季</span></div>
    <div class="tab-nutrition" title="健康 AI 助手" @click="openOverlay('assistant')"><span>💬</span></div>
    <div class="tab" :class="{ active: store.activeTab === 'shiyun' }" @click="switchTab('shiyun')"><span class="tab-label">食韵</span></div>
    <div class="tab" :class="{ active: store.activeTab === 'profile' }" @click="switchTab('profile')"><span class="tab-label">我的</span></div>
  </nav>
</template>
