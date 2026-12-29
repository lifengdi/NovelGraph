<script setup lang="ts">
import UModal from '@/components/ui/UModal.vue'
import USelect from '@/components/ui/USelect.vue'
import { reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { useWorldStore } from '@/stores/world'
import { useKeyringStore } from '@/stores/keyring'
import { useSessionStore } from '@/stores/session'

const show = defineModel<boolean>('show', { required: true })
const world = useWorldStore()
const ring = useKeyringStore()
const session = useSessionStore()
const router = useRouter()
const msg = useMessage()
const form = reactive({ name: '', description: '', genre: '修仙', cal: '纪元', epoch: '', book: '', encrypt: false })
// 默认值跟着用户状态走：有密钥对且已解锁时默认加密；没设口令的用户只能选不加密
watch(show, (v) => { if (v) form.encrypt = session.hasKeypair && ring.unlocked })
const err = ref('')
const busy = ref(false)

async function submit() {
  err.value = ''
  if (!form.name.trim()) return (err.value = '世界名不能为空')
  if (!form.book.trim()) return (err.value = '请填第一本书的书名')
  if (form.encrypt && !session.hasKeypair) return (err.value = '加密需要先设置加密口令（个人设置 → 加密）')
  if (form.encrypt && !ring.unlocked) return (err.value = '正文加密需要先解锁加密口令')
  busy.value = true
  try {
    const w = await world.createWorld({
      name: form.name.trim(),
      description: form.description || undefined,
      genre: form.genre,
      encrypt_body: form.encrypt,
      preset: form.genre === '空白' ? 'blank' : 'xianxia',
      calendar: { name: form.cal, epoch: form.epoch },
      firstBook: form.book,
    })
    show.value = false
    msg.success('已新建世界「' + w.name + '」')
    await router.push({ name: 'world-home', params: { world: w.id } })
  } catch (e) {
    err.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal v-model:show="show" :mask-closable="false">
    <div>
      <form class="card" style="width: 560px" @submit.prevent="submit">
        <h2>新建世界</h2>
        <label class="field"><span>世界名 *</span><input v-model="form.name" class="input" autofocus /></label>
        <label class="field"><span>简介</span><textarea v-model="form.description" class="input" style="min-height: 56px" /></label>
        <label class="field">
          <span>题材预设（决定默认启用哪些设定类型）</span>
          <USelect v-model="form.genre"><option>修仙</option><option>武侠</option><option>玄幻</option><option>都市</option><option>科幻</option><option>空白</option></USelect>
        </label>
        <div class="grid g2" style="gap: 0 10px">
          <label class="field"><span>世界历名称</span><input v-model="form.cal" class="input" /></label>
          <label class="field"><span>元年是</span><input v-model="form.epoch" class="input" /></label>
        </div>
        <label class="field"><span>第一本书的书名 *</span><input v-model="form.book" class="input" /></label>
        <div class="field">
          <span>正文存储方式（建好后、写下第一章之前还能改）</span>
          <div class="choice">
            <button type="button" class="opt" :class="{ on: !form.encrypt }" @click="form.encrypt = false">
              <b>不加密</b>
              <small>正文明文存在云端，靠账号权限保护。云端可以检索正文，多人协作更简单。</small>
            </button>
            <button type="button" class="opt" :class="{ on: form.encrypt }" :disabled="!session.hasKeypair" @click="form.encrypt = true">
              <b>客户端加密</b>
              <small v-if="session.hasKeypair">正文在浏览器里加密，云端只存密文。更安全，但正文检索只能在本地做。</small>
              <small v-else>需要先在「个人设置 → 加密」里设置加密口令。</small>
            </button>
          </div>
        </div>
        <div class="err-text">{{ err }}</div>
        <div class="row">
          <button class="btn pri" type="submit" :disabled="busy">{{ busy ? '创建中…' : '创建' }}</button>
          <button class="btn" type="button" :disabled="busy" @click="show = false">取消</button>
        </div>
      </form>
    </div>
  </UModal>
</template>

<style scoped>
.choice { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 4px; }
.opt { text-align: left; font: inherit; padding: 10px 12px; border: 1px solid var(--line); border-radius: 8px; background: var(--input-bg); color: var(--text); cursor: pointer; transition: border-color .15s, box-shadow .15s, background .15s; }
.opt b { display: block; margin-bottom: 2px; }
.opt small { color: var(--muted); line-height: 1.5; display: block; }
.opt:hover:not(:disabled) { border-color: var(--brand); }
.opt.on { border-color: var(--brand); background: var(--brand2); box-shadow: 0 0 0 1px var(--brand) inset; }
.opt:disabled { opacity: .55; cursor: not-allowed; }
</style>
