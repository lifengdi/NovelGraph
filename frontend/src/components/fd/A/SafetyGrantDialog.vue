<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
// 授权正文前核对成员的安全码（6.2、16.3；对照演示页 safetyCheck）。
// 安全码在本机由对方公钥重算；所有者在带外（电话、当面）与对方逐组比对，勾选后才能点"授权正文"。
import { computed, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { api } from '@/api/client'
import type { World } from '@/api/types'
import { errText } from '@/components/fd/B/util'
import { grantMember, memberFingerprint, memberKeyState, setMemberTrusted, unwrapOwn, type MemberEx } from './keys'
import { formatFingerprint } from '@/crypto'

const props = defineProps<{ world: World; member: MemberEx | null; version: number; keyChanged?: boolean }>()
const show = defineModel<boolean>('show', { required: true })
const emit = defineEmits<{ done: [] }>()
const msg = useMessage()

const code = ref('')
const serverCode = ref('')
const sure = ref(false)
const busy = ref(false)
const err = ref('')

const mismatch = computed(() => !!serverCode.value && !!code.value && serverCode.value !== code.value)

watch(
  () => [show.value, props.member?.user_id, props.member?.key_no] as const,
  async ([on]) => {
    sure.value = false
    err.value = ''
    code.value = ''
    serverCode.value = ''
    if (!on || !props.member) return
    const fp = await memberFingerprint(props.member)
    code.value = fp ? formatFingerprint(fp) : ''
    serverCode.value = props.member.fingerprint ? formatFingerprint(props.member.fingerprint) : ''
  },
  { immediate: true },
)

async function grant() {
  const m = props.member
  if (!m || !sure.value || busy.value) return
  busy.value = true
  err.value = ''
  try {
    // 授权前重新取一次成员，确认他的公钥没在你核对之后被换掉
    const fresh = (await api.get<MemberEx[]>(`/worlds/${props.world.id}/members`)).find((x) => x.user_id === m.user_id)
    if (!fresh) throw new Error('这个成员已经不在世界里了')
    const fp = await memberFingerprint(fresh)
    if (!fp || formatFingerprint(fp) !== code.value) throw new Error('对方的密钥刚刚发生了变化，请关闭后重新核对新的安全码')
    const raw = await unwrapOwn(props.world.id, props.version)
    try {
      await grantMember({ world: props.world, member: fresh, version: props.version, dekRaw: raw, replaceOld: props.keyChanged && memberKeyState(fresh, true) === 'key_changed' })
    } finally {
      raw.fill(0)
    }
    await setMemberTrusted(m.user_id, props.world.id, fp)
    msg.success(`已用 ${m.username} 的公钥包裹世界密钥并签名`)
    show.value = false
    emit('done')
  } catch (e) {
    err.value = errText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="!busy">
    <div class="card" style="width: 560px" role="dialog" :aria-label="`核对 ${member?.username ?? ''} 的安全码`">
      <template v-if="member">
      <h3>核对 {{ member.username }} 的安全码</h3>
      <div v-if="keyChanged" class="banner err" role="alert">
        ⚠ {{ member.username }} 换了密钥对（密钥号 {{ member.granted_key_no }} → {{ member.key_no }}）。之前的授权已经失效，必须重新带外核对安全码，不能沿用旧的核对结果。
      </div>
      <p class="small">
        安全码由本机按对方的公钥计算（不使用服务器给的值）。请通过电话、当面或其他可信渠道，让 {{ member.username }} 念出他自己看到的安全码，逐组比对。
        {{ version > world.key_version ? `这次授权的是新密钥（第 ${version} 版）。` : '' }}
      </p>
      <div class="fp" data-test="safety-code" aria-label="安全码">{{ code }}</div>
      <div class="small muted" style="margin-top: 6px">密钥号 {{ member.key_no }} · 本机重算 · 10 组 × 4 位，共 40 位十六进制</div>
      <div v-if="mismatch" class="banner err" style="margin-top: 8px" role="alert">
        服务器给出的安全码（{{ serverCode }}）与按公钥重算的不一致。服务器的数据不可信，不要授权，请联系管理员。
      </div>
      <label class="small" style="display: block; margin-top: 12px">
        <input v-model="sure" type="checkbox" :disabled="mismatch" data-test="sure" /> 我已和 {{ member.username }} 核对，完全一致
      </label>
      <div v-if="err" class="err-text small" style="margin-top: 8px" role="alert">{{ err }}</div>
      <div class="row" style="margin-top: 12px; justify-content: flex-end">
        <button class="btn" :disabled="busy" @click="show = false">不一致，取消</button>
        <button class="btn pri" :disabled="!sure || busy || mismatch" data-test="grant" @click="grant">{{ busy ? '授权中…' : '授权正文' }}</button>
      </div>
      <p class="small muted" style="margin-top: 8px">授权 = 用对方公钥包裹世界密钥（ECDH + AES-KW）并用你的签名私钥签名，上传的只是密文包裹。</p>
      </template>
    </div>
  </UModal>
</template>

<style scoped>
.err-text { color: var(--err); }
</style>
