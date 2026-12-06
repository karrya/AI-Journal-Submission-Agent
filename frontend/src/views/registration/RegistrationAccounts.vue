<script setup lang="ts">
import axios from 'axios'
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import { revealAuthorRegistrationPassword } from '../../api/authors'
import { getSafeRequestId } from '../../api/client'
import {
  getRegistrationAccounts,
  type RegistrationAccount,
} from '../../api/registration'

const RESULT_LABELS: Record<RegistrationAccount['result'], string> = {
  SUCCESS: '注册成功',
  FAILED: '注册失败',
  PENDING: '进行中',
  CANCELLED: '已取消',
}

const accounts = ref<RegistrationAccount[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const resultFilter = ref<RegistrationAccount['result'] | ''>('')
const loading = ref(false)
const errorMessage = ref('')
const revealedPasswords = reactive<Record<string, string>>({})
const passwordErrors = reactive<Record<string, string>>({})
const passwordBusyKey = ref<string | null>(null)
let loadSequence = 0
let revealGeneration = 0

function accountKey(item: RegistrationAccount): string {
  return `${item.author_id}-${item.journal_id ?? 'none'}`
}

function clearPasswords(): void {
  revealGeneration += 1
  for (const key of Object.keys(revealedPasswords)) delete revealedPasswords[key]
  for (const key of Object.keys(passwordErrors)) delete passwordErrors[key]
  passwordBusyKey.value = null
}

function safeError(error: unknown, fallback: string): string {
  const requestId = getSafeRequestId(error)
  return requestId ? `${fallback} 请求 ID：${requestId}` : fallback
}

async function loadAccounts(): Promise<void> {
  const sequence = ++loadSequence
  loading.value = true
  errorMessage.value = ''
  clearPasswords()
  try {
    const result = await getRegistrationAccounts({
      page: page.value,
      page_size: pageSize,
      result: resultFilter.value || undefined,
    })
    if (sequence !== loadSequence) return
    accounts.value = result.items
    total.value = result.total
  } catch (error) {
    if (sequence !== loadSequence) return
    accounts.value = []
    total.value = 0
    errorMessage.value = safeError(error, '无法加载注册账号。')
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}

function applyFilters(): void {
  page.value = 1
  void loadAccounts()
}

function changePage(target: number): void {
  page.value = target
  void loadAccounts()
}

async function revealPassword(item: RegistrationAccount): Promise<void> {
  const key = accountKey(item)
  if (passwordBusyKey.value) return
  passwordBusyKey.value = key
  passwordErrors[key] = ''
  const generation = revealGeneration
  try {
    const result = await revealAuthorRegistrationPassword(item.author_id)
    if (generation !== revealGeneration) return
    revealedPasswords[key] = result.password
  } catch (error) {
    if (generation !== revealGeneration) return
    const code = axios.isAxiosError(error)
      ? (error.response?.data as { code?: string } | undefined)?.code
      : undefined
    passwordErrors[key] = code === 'REGISTRATION_PASSWORD_NOT_SET'
      ? '尚未设置注册密码。请先在作者详情中设置。'
      : safeError(error, '无法查看注册密码。')
  } finally {
    if (generation === revealGeneration && passwordBusyKey.value === key) {
      passwordBusyKey.value = null
    }
  }
}

function hidePassword(item: RegistrationAccount): void {
  delete revealedPasswords[accountKey(item)]
}

function formatDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN')
}

onMounted(() => { void loadAccounts() })
onUnmounted(() => {
  loadSequence += 1
  clearPasswords()
})
</script>

<template>
  <section
    class="workbench-panel accounts-panel"
    data-test="registration-accounts"
    aria-labelledby="registration-accounts-title"
    :aria-busy="loading"
  >
    <div class="section-heading">
      <div>
        <p class="section-kicker">02 · 注册账号</p>
        <h2 id="registration-accounts-title">账号与密码</h2>
        <p class="account-intro">按作者和期刊汇总注册结果。密码仅在点击查看后显示，离开此页签或刷新列表会立即隐藏。</p>
      </div>
      <button type="button" class="secondary-button" :disabled="loading" @click="loadAccounts">刷新</button>
    </div>

    <form class="account-filters" aria-label="注册账号筛选" @submit.prevent="applyFilters">
      <label for="account-result-filter">注册结果</label>
      <select id="account-result-filter" v-model="resultFilter" data-test="account-result-filter">
        <option value="">全部结果</option>
        <option value="SUCCESS">注册成功</option>
        <option value="PENDING">进行中</option>
        <option value="FAILED">注册失败</option>
        <option value="CANCELLED">已取消</option>
      </select>
      <button type="submit" class="secondary-button" :disabled="loading">应用筛选</button>
    </form>

    <p v-if="errorMessage" class="inline-alert" role="alert">
      {{ errorMessage }}
      <button type="button" class="text-button" @click="loadAccounts">重试</button>
    </p>
    <p v-if="loading" role="status">正在加载注册账号…</p>
    <div v-else-if="!errorMessage && accounts.length === 0" class="empty-state">
      <strong>暂无符合条件的注册账号</strong>
    </div>
    <div v-if="accounts.length" class="account-table-wrap">
      <table>
        <caption>共 {{ total }} 个作者与期刊组合；密码不会在列表请求中返回。</caption>
        <thead>
          <tr>
            <th scope="col">作者</th>
            <th scope="col">出版社 / 期刊</th>
            <th scope="col">登录账号</th>
            <th scope="col">密码</th>
            <th scope="col">注册结果</th>
            <th scope="col">最近活动</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in accounts" :key="accountKey(item)">
            <td>{{ item.author_name }}</td>
            <td>{{ item.publisher_name }} / {{ item.journal_name }}</td>
            <td><code>{{ item.registration_email }}</code></td>
            <td class="password-cell">
              <template v-if="revealedPasswords[accountKey(item)]">
                <code :data-test="`account-password-${accountKey(item)}`">{{ revealedPasswords[accountKey(item)] }}</code>
                <button
                  type="button"
                  class="text-button"
                  :data-test="`hide-account-password-${accountKey(item)}`"
                  @click="hidePassword(item)"
                >隐藏密码</button>
              </template>
              <template v-else>
                <span aria-label="密码已隐藏">••••••••</span>
                <button
                  type="button"
                  class="text-button"
                  :data-test="`reveal-account-password-${accountKey(item)}`"
                  :disabled="Boolean(passwordBusyKey)"
                  @click="revealPassword(item)"
                >{{ passwordBusyKey === accountKey(item) ? '正在查看…' : '显示密码' }}</button>
              </template>
              <p
                v-if="passwordErrors[accountKey(item)]"
                class="password-error"
                role="alert"
                :data-test="`account-password-error-${accountKey(item)}`"
              >{{ passwordErrors[accountKey(item)] }}</p>
            </td>
            <td>
              <span class="status-badge" :class="`status-${item.result.toLowerCase()}`">{{ RESULT_LABELS[item.result] }}</span>
              <small>{{ item.success_count }} 次成功 · {{ item.failed_count }} 次失败 · {{ item.cancelled_count }} 次取消</small>
            </td>
            <td>{{ formatDate(item.last_activity_at) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <nav v-if="total > pageSize" class="pagination" aria-label="注册账号分页">
      <button type="button" class="secondary-button" :disabled="page === 1 || loading" @click="changePage(page - 1)">上一页</button>
      <span>第 {{ page }} 页 · 共 {{ total }} 条</span>
      <button type="button" class="secondary-button" :disabled="page * pageSize >= total || loading" @click="changePage(page + 1)">下一页</button>
    </nav>
  </section>
</template>

<style scoped>
.accounts-panel { margin-bottom: 22px; padding: 24px; background: var(--surface); border: 1px solid var(--line); border-radius: 12px; }
.section-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 20px; }
.section-kicker { margin: 0 0 7px; color: #526c96; font-size: 11px; font-weight: 700; letter-spacing: .12em; }
h2 { margin: 0 0 8px; font-size: 20px; }
.account-intro { max-width: 760px; margin: 0; color: var(--ink-secondary); line-height: 1.6; }
.account-filters { display: flex; align-items: end; gap: 10px; margin-bottom: 16px; }
.account-filters label { font-size: 12px; font-weight: 650; }
select { min-height: 40px; padding: 8px 10px; color: var(--ink); background: #fff; border: 1px solid #bdc8d8; border-radius: 7px; }
button { min-height: 38px; cursor: pointer; }
button:disabled { cursor: not-allowed; opacity: .58; }
.secondary-button { padding: 9px 14px; color: #28466f; background: #fff; border: 1px solid #b9c6d8; border-radius: 7px; font-weight: 650; }
.text-button { display: block; min-height: 32px; padding: 4px 0; color: #285fbd; background: transparent; border: 0; text-decoration: underline; text-underline-offset: 3px; }
.inline-alert { padding: 11px 13px; color: #7e2828; background: #fff5f4; border: 1px solid #ebc7c3; border-radius: 8px; }
.inline-alert .text-button { display: inline; }
.empty-state { padding: 22px; text-align: center; background: var(--surface-soft); border: 1px dashed #bdc8d8; border-radius: 8px; }
.account-table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
caption { margin-bottom: 10px; color: var(--ink-secondary); text-align: left; }
th, td { padding: 12px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--line); }
th { color: #40506a; background: var(--surface-soft); }
td code { overflow-wrap: anywhere; }
.password-cell { min-width: 150px; }
.password-cell > code { display: block; margin-bottom: 5px; }
.password-error { max-width: 240px; margin: 6px 0 0; color: #8b2b2b; font-size: 12px; line-height: 1.5; }
.status-badge { display: inline-flex; width: fit-content; padding: 4px 8px; border: 1px solid #ccd4df; border-radius: 6px; font-size: 12px; white-space: nowrap; }
.status-success { color: #245c47; background: #eff8f3; border-color: #b9d9c8; }
.status-failed { color: #8b2b2b; background: #fff3f2; border-color: #e4bab6; }
.status-pending { color: #28558f; background: #eff5fd; border-color: #c1d3eb; }
.status-cancelled { color: #4e5b6e; background: #f3f5f8; }
td small { display: block; margin-top: 7px; color: var(--ink-secondary); line-height: 1.5; }
.pagination { display: flex; align-items: center; justify-content: center; gap: 12px; margin-top: 16px; }
@media (max-width: 760px) {
  .accounts-panel { padding: 17px; }
  .section-heading, .account-filters { align-items: stretch; flex-direction: column; }
  .secondary-button, .text-button { min-height: 44px; }
}
</style>
