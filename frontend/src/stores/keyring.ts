// 密钥环：私钥（不可导出 CryptoKey）与各世界各版本的 DEK 只存在内存里；锁定时清空。
// 故意不放进 Pinia 的响应式 state，避免 Vue 代理 CryptoKey 或被 devtools 序列化。
import { defineStore } from 'pinia'
import { computed, ref, shallowRef } from 'vue'
import { fingerprintHex, type Dek, type UnlockedKeys, type KeypairRecord } from '@/crypto'

let keys: UnlockedKeys | null = null
let record: KeypairRecord | null = null
const deks = new Map<string, Map<number, Dek>>()

export const useKeyringStore = defineStore('keyring', () => {
  const unlocked = ref(false)
  const skipped = ref(false) // 用户选了"先不解锁"
  const keyNo = ref<number | null>(null)
  const fingerprint = shallowRef<string | null>(null) // 自己的 40 位安全码（客户端重算）
  const version = ref(0) // DEK 变化时递增，驱动界面刷新
  const locked = computed(() => !unlocked.value)

  async function setKeys(k: UnlockedKeys, rec: KeypairRecord) {
    keys = k
    record = rec
    keyNo.value = k.keyNo
    fingerprint.value = await fingerprintHex(k.ecdhPub, k.signPub)
    unlocked.value = true
    skipped.value = false
  }
  function lock() {
    keys = null
    record = null
    deks.clear()
    unlocked.value = false
    fingerprint.value = null
    version.value++
  }
  const getKeys = () => keys
  const getRecord = () => record
  function setDek(worldId: string, v: number, d: Dek) {
    if (!deks.has(worldId)) deks.set(worldId, new Map())
    deks.get(worldId)!.set(v, d)
    version.value++
  }
  function dropWorld(worldId: string) {
    deks.delete(worldId)
    version.value++
  }
  const getDek = (worldId: string, v: number): Dek | undefined => deks.get(worldId)?.get(v)
  const hasWorld = (worldId: string) => (deks.get(worldId)?.size ?? 0) > 0

  return { unlocked, locked, skipped, keyNo, fingerprint, version, setKeys, lock, getKeys, getRecord, setDek, dropWorld, getDek, hasWorld }
})
