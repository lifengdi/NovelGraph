<script setup lang="ts">
import { computed } from 'vue'
import { darkTheme, NConfigProvider, NDialogProvider, NMessageProvider, zhCN, dateZhCN, type GlobalThemeOverrides } from 'naive-ui'
import AppRoot from './AppRoot.vue'
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()
// 保持演示页观感：主色 #2f6f5e，圆角 6px，字体沿用系统栈
const overrides = computed<GlobalThemeOverrides>(() => ({
  common: {
    primaryColor: ui.dark ? '#3f9a80' : '#2f6f5e',
    primaryColorHover: ui.dark ? '#4fae93' : '#3a8670',
    primaryColorPressed: ui.dark ? '#357f69' : '#25584a',
    primaryColorSuppl: ui.dark ? '#3f9a80' : '#2f6f5e',
    borderRadius: '6px',
    fontFamily: '-apple-system, "PingFang SC", "Microsoft YaHei", sans-serif',
    bodyColor: ui.dark ? '#0f1720' : '#f5f6f8',
  },
  Card: { borderRadius: '10px' },
  Select: {
    peers: {
      InternalSelection: { borderRadius: '8px', heightMedium: '34px', heightSmall: '28px' },
      InternalSelectMenu: ui.dark
        ? { color: '#16202b', borderRadius: '10px', optionColorPending: 'rgba(63,154,128,.16)', optionColorActive: 'rgba(63,154,128,.26)', optionTextColorActive: '#6fd0b3' }
        : { borderRadius: '10px', optionColorPending: 'rgba(47,111,94,.08)', optionColorActive: 'rgba(47,111,94,.14)', optionTextColorActive: '#2f6f5e' },
    },
  },
}))
</script>

<template>
  <NConfigProvider :theme="ui.dark ? darkTheme : null" :theme-overrides="overrides" :locale="zhCN" :date-locale="dateZhCN" abstract>
    <NMessageProvider>
      <NDialogProvider>
        <AppRoot />
      </NDialogProvider>
    </NMessageProvider>
  </NConfigProvider>
</template>
