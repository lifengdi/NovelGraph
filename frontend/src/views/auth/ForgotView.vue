<script setup lang="ts">
import { RouterLink } from 'vue-router'
import AuthLayout from '@/components/AuthLayout.vue'
</script>

<template>
  <AuthLayout>
    <h3>忘记登录密码</h3>
    <div class="small">
      <p>本系统是自建部署，没有邮件找回。</p>
      <p><b>有其他管理员：</b>请他在"系统管理 → 用户管理"里为你重置，你会拿到一个一次性临时密码，首次登录后请立刻修改。</p>
      <p><b>你是唯一的管理员：</b>在服务器上运行：</p>
      <pre style="background: var(--panel2); padding: 8px; border-radius: 6px; overflow: auto">novelgraph admin reset-password &lt;用户名&gt;</pre>
      <p class="muted">重置登录密码<b>不影响</b>正文。正文由加密口令保护。</p>
    </div>
    <RouterLink class="btn" style="width: 100%; display: block; text-align: center; text-decoration: none" to="/login">返回登录</RouterLink>
  </AuthLayout>
</template>
