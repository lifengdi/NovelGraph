// 手写的常用响应类型（schema.d.ts 里很多响应是 unknown）。
export interface User {
  id: string
  username: string
  is_admin: boolean
}
export interface SessionInfo {
  initialized: boolean
  authenticated?: boolean
  stage?: 'password' | 'full'
  csrf?: string
  user?: User
  has_keypair?: boolean
  totp_enabled?: boolean
}
export type Role = 'owner' | 'editor' | 'viewer'
export interface WorldRotation {
  to_version: number
  started_by?: string
  progress?: unknown
}
export interface World {
  id: string
  name: string
  description: string | null
  genre: string | null
  calendar: Record<string, unknown>
  settings: Record<string, unknown>
  encrypt_body: boolean
  key_version: number
  rotation: WorldRotation | null
  rotation_required: boolean
  /** 正在关闭正文加密（迁移 012）：{started_by, started_at} */
  decryption?: { started_by: string; started_at: string } | null
  version: number
  role: Role
  n_books?: number
  n_entities?: number
  archived_at?: string | null
}
export interface Book {
  id: string
  world_id: string
  name: string
  seq: number
  summary?: string | null
  version: number
}
export interface Member {
  user_id: string
  username: string
  role: Role
  key_no: number | null
  fingerprint: string | null
  ecdh_pub: string | null
  sign_pub: string | null
  has_key: boolean
}
export interface Notice {
  id: number | string
  kind: string
  title: string
  link?: string | null
  read_at?: string | null
  created_at: string
  world_id?: string | null
}
