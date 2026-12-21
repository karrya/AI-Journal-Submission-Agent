<script setup lang="ts">
import { computed, ref } from 'vue'
import AppModal from './AppModal.vue'
import type { RegistrationHandoff } from '../api/registration'

const props = withDefaults(defineProps<{
  handoff: RegistrationHandoff
  busy?: boolean
  error?: string
}>(), {
  busy: false,
  error: '',
})

const emit = defineEmits<{
  resume: [taskId: string]
  cancel: []
  confirmManual: [taskId: string, evidenceRef: string]
  openManualBrowser: [taskId: string]
}>()

const evidenceRef = ref('')
const canConfirm = computed(() => (
  evidenceRef.value.trim().length > 0 && !props.busy
))

function openManualPage(): void {
  emit('openManualBrowser', props.handoff.task_id)
}

function confirmManual(): void {
  if (!canConfirm.value) return
  emit('confirmManual', props.handoff.task_id, evidenceRef.value.trim())
}
</script>

<template>
  <AppModal
    :model-value="true"
    title="需要人工接管"
    description="点击后会打开浏览器并自动填写已保存资料；如遇 Cloudflare/人机验证，会先打开普通 Chrome，验证完成后 Playwright 自动接管。"
    :busy="busy"
    @cancel="emit('cancel')"
  >
    <div data-test="registration-handoff-dialog">
      <p>{{ handoff.reason }}</p>
      <p v-if="handoff.resumable">浏览器会自动填写可识别字段；请先在已打开的浏览器中处理页面，完成后点击“处理完毕，继续执行”。</p>
      <p v-else>浏览器会自动填写可识别字段；请不要在弹窗中输入密码或验证码。</p>
      <button class="text-button" type="button" data-test="open-manual-page" @click="openManualPage">打开人工处理页面</button>
      <label for="manual-evidence">人工注册证据</label>
      <input
        id="manual-evidence"
        v-model="evidenceRef"
        data-test="manual-evidence"
        maxlength="255"
        placeholder="账号 ID、注册邮箱或确认页链接"
      >
      <p v-if="error" class="field-error" data-test="manual-confirm-error">{{ error }}</p>
    </div>
    <template #footer>
      <button v-if="handoff.resumable" class="action-button" type="button" data-test="resume-registration" :disabled="busy" @click="emit('resume', handoff.task_id)">
        {{ busy ? '正在恢复…' : '处理完毕，继续执行' }}
      </button>
      <button class="action-button action-button--create" type="button" data-test="confirm-manual-registration" :disabled="!canConfirm" @click="confirmManual">
        我已手动完成注册
      </button>
    </template>
  </AppModal>
</template>
