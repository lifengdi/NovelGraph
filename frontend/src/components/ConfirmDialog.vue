<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'

const show = defineModel<boolean>('show', { required: true })
withDefaults(defineProps<{ title: string; content?: string; okText?: string; danger?: boolean; loading?: boolean; okDisabled?: boolean }>(), { okText: '确定' })
const emit = defineEmits<{ ok: []; cancel: [] }>()
const close = () => {
  show.value = false
  emit('cancel')
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="!loading">
    <div class="card" style="width: min(420px, 100%)" role="alertdialog" :aria-label="title">
      <h3>{{ title }}</h3>
      <p v-if="content" class="muted">{{ content }}</p>
      <slot />
      <div class="row" style="justify-content: flex-end; margin-top: 12px">
        <button class="btn" :disabled="loading" @click="close">取消</button>
        <button class="btn pri" :style="danger ? 'background:var(--err);border-color:var(--err)' : ''" :disabled="loading || okDisabled" @click="emit('ok')">{{ okText }}</button>
      </div>
    </div>
  </UModal>
</template>
