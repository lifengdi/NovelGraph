<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// N8：第一次进入世界核对所有者安全码；所有者安全码变化时拦截。
import { computed } from 'vue'
import { useWorldStore } from '@/stores/world'

const world = useWorldStore()
const show = computed(() => world.keyState === 'verify_owner' || world.keyState === 'owner_changed')
const changed = computed(() => world.keyState === 'owner_changed')
</script>

<template>
  <UModal :show="show" :mask-closable="false" @close="world.keyState = 'waiting_owner'">
    <div class="card" style="width: 480px" role="alertdialog" aria-label="核对所有者安全码">
      <template v-if="world.ownerCheck">
      <h3>{{ changed ? '⚠ 所有者的安全码变了' : '核对所有者安全码' }}</h3>
      <p v-if="!changed" class="small muted">
        你第一次进入这个世界。请用电话、当面或其他渠道，和所有者 <b>{{ world.ownerCheck.name }}</b> 核对下面的安全码。一致再继续，不一致说明密钥可能被替换。
      </p>
      <p v-else class="small" style="color: var(--err)">
        本机记住的所有者安全码和现在的不一样（对方换了密钥对，或有人在替换）。在带外重新核对之前，不会解开正文。
      </p>
      <div class="fp">{{ world.ownerCheck.fingerprint }}</div>
      <div v-if="changed && world.ownerCheck.expected" class="small muted" style="margin-top: 6px">之前核对过的：<span class="mono">{{ world.ownerCheck.expected }}</span></div>
      <div class="row" style="justify-content: flex-end; margin-top: 12px">
        <button class="btn" @click="world.keyState = 'waiting_owner'">暂不核对（只看设定）</button>
        <button class="btn pri" @click="world.confirmOwner()">{{ changed ? '已重新核对，信任新的安全码' : '已核对，一致' }}</button>
      </div>
      </template>
    </div>
  </UModal>
</template>
