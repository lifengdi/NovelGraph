// 世界内按成员角色判断能做什么。页面用 const can = useCan()，模板里 v-if="can.write" / "can.owner"。
// 角色：owner 所有者（全部）、editor 编辑（读写内容）、viewer 只读。服务端仍会校验，这里只负责不展示没权限的入口。
import { computed } from 'vue'
import { useWorldStore } from '@/stores/world'

export function useCan() {
  const world = useWorldStore()
  const role = computed(() => world.current?.role ?? null)
  return {
    role,
    /** 新建 / 编辑 / 删除设定、关系、章节、大纲、伏笔等内容（owner、editor） */
    write: computed(() => role.value === 'owner' || role.value === 'editor'),
    /** 世界设置、成员、加密、彻底删除等（仅 owner） */
    owner: computed(() => role.value === 'owner'),
    /** 只读成员 */
    viewer: computed(() => role.value === 'viewer'),
  }
}
