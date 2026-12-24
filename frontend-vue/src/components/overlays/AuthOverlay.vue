<script setup>
import { ref } from 'vue'
import { store, closeOverlay } from '../../store'
import { authDemoLogin, authLogin, authRegister, loadHome, loadProfile } from '../../api'
import { toast } from '../../ui'

const mode = ref('login') // login | register
const username = ref('')
const password = ref('')
const nickname = ref('')
const loading = ref(false)
const errMsg = ref('')

const afterSuccess = async () => {
  closeOverlay('auth')
  await Promise.all([loadProfile(), loadHome()])
  // 新注册用户档案未完成：强制进入首次个人信息填写引导
  if (store.profile && store.profile.completed === false) {
    store.onboarding = true
    return
  }
  toast('欢迎回来，' + (store.user?.nickname || ''))
}

const submit = async () => {
  errMsg.value = ''
  if (!username.value.trim() || !password.value.trim()) {
    errMsg.value = '请输入用户名和密码'
    return
  }
  loading.value = true
  const res =
    mode.value === 'login'
      ? await authLogin(username.value.trim(), password.value)
      : await authRegister(username.value.trim(), password.value, nickname.value.trim() || username.value.trim())
  loading.value = false
  if (res?.code === 0) {
    await afterSuccess()
  } else {
    errMsg.value = res?.message || '操作失败，请重试'
  }
}

const demo = async () => {
  errMsg.value = ''
  loading.value = true
  const res = await authDemoLogin()
  loading.value = false
  if (res?.code === 0) {
    await afterSuccess()
  } else {
    errMsg.value = res?.message || '体验登录失败'
  }
}
</script>

<template>
  <div class="overlay feature" :class="{ open: store.overlays.auth }">
    <div class="feature-panel">
      <div class="f-hero">
        <div class="f-back" v-if="store.token" @click="closeOverlay('auth')">←</div>
        <div class="f-title">{{ mode === 'login' ? '登录膳识家' : '注册新账号' }}</div>
      </div>
      <div class="f-body">
        <section class="card" style="margin-top:4px">
        <div class="card-title">🥬 你的 AI 饮食管家</div>
        <p class="muted" style="margin-bottom:14px">登录后可保存个人健康档案、过敏原硬拦截规则与三餐营养追踪数据。</p>

        <div style="display:flex;flex-direction:column;gap:10px">
          <input class="input" v-model="username" placeholder="用户名或手机号" />
          <input class="input" v-if="mode === 'register'" v-model="nickname" placeholder="昵称（选填）" />
          <input class="input" type="password" v-model="password" placeholder="密码（至少 6 位）" @keyup.enter="submit" />
        </div>

        <p v-if="errMsg" style="color:#d93025;font-size:13px;margin-top:8px">{{ errMsg }}</p>

        <button class="btn btn-primary" style="margin-top:14px" :disabled="loading" @click="submit">
          {{ loading ? '请稍候...' : mode === 'login' ? '登录' : '注册并登录' }}
        </button>

        <button class="btn btn-dark" style="margin-top:8px" :disabled="loading" @click="demo">
          ✨ 体验账号一键登录
        </button>

        <div style="text-align:center;margin-top:14px;font-size:13px;color:#666">
          <span style="cursor:pointer;text-decoration:underline" @click="mode = mode === 'login' ? 'register' : 'login'">
            {{ mode === 'login' ? '没有账号？去注册' : '已有账号？去登录' }}
          </span>
        </div>
      </section>
      </div>
    </div>
  </div>
</template>
