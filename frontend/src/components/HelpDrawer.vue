<script setup lang="ts">
import { NDrawer, NDrawerContent } from 'naive-ui'
import { computed } from 'vue'
import { useUiStore } from '@/stores/ui'
import { useViewport } from '@/composables/useViewport'

const ui = useUiStore()
const { isPhone } = useViewport()
// 手机全屏，其余 440px
const drawerW = computed(() => (isPhone.value ? '100%' : 440))
const mac = /Mac|iPhone|iPad/.test(navigator.platform)
const mod = mac ? '⌘' : 'Ctrl'
const keys: [string, string][] = [
  [`${mod} + S`, '保存（章节编辑页会触发 AI 同步）'],
  [`${mod} + K`, '全局搜索'],
  [`${mod} + N`, '新建'],
  ['Esc', '关闭弹窗'],
  ['?', '打开帮助'],
]
const concepts: [string, string][] = [
  ['世界', '一套设定。几本书可以共用一个世界'],
  ['书', '世界里的一部作品，章节从 1 开始'],
  ['章节区间', '关系、状态在哪几章成立，例如"师徒 第 8–234 章"'],
  ['同步批次', '保存一章时 AI 写入的一组变更，能整批撤销'],
  ['加密口令', '解开正文的口令，和登录密码无关；忘了只能用恢复码'],
  ['安全码', '公钥的指纹。所有者与成员要在电话或当面核对一致，才能授权正文'],
]
const faq: [string, string][] = [
  ['忘了加密口令怎么办？', '在解锁页点"忘记加密口令？用恢复码"，输入 12 个词，重设口令。正文不用重新加密。'],
  ['忘了登录密码怎么办？', '请管理员在"用户管理"里重置；唯一管理员需要在服务器上执行 novelgraph admin reset-password。'],
  ['为什么显示"等待所有者授权正文"？', '正文只在浏览器里加密。所有者核对你的安全码后，手动授权，你才能读正文。'],
  ['"数据已被修改"是什么意思？', '别处更新了同一份数据。选"刷新"取最新版本，或"对比"后再合并。'],
]
function restart() {
  ui.helpOpen = false
  ui.guideStep = 0
}
</script>

<template>
  <NDrawer v-model:show="ui.helpOpen" :width="drawerW" placement="right">
    <NDrawerContent title="帮助" closable>
      <h3>快捷键</h3>
      <table>
        <tr v-for="[k, d] in keys" :key="k">
          <td><code>{{ k }}</code></td>
          <td>{{ d }}</td>
        </tr>
      </table>
      <h3 style="margin-top: 16px">概念</h3>
      <div class="kv small">
        <template v-for="[k, d] in concepts" :key="k">
          <div>{{ k }}</div>
          <div>{{ d }}</div>
        </template>
      </div>
      <h3 style="margin-top: 16px">常见问题</h3>
      <div v-for="[q, a] in faq" :key="q" style="margin-bottom: 10px">
        <b>{{ q }}</b>
        <div class="muted small">{{ a }}</div>
      </div>
      <button class="btn pri" style="margin-top: 8px" @click="restart">开始新手引导</button>
    </NDrawerContent>
  </NDrawer>
</template>
