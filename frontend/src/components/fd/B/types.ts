export type FieldKind = 'text' | 'longtext' | 'number' | 'enum' | 'multi' | 'bool' | 'ref'

export interface SchemaField {
  name: string
  kind: FieldKind
  options: string[]
  required: boolean
  indexed: boolean
  default: unknown
}

export interface SchemaBody {
  group?: string | null
  display?: Record<string, unknown>
  fields: SchemaField[]
  refs?: Record<string, unknown>
}

export interface SchemaRow {
  id: string
  type_name: string
  parent: string | null
  rev: number
  body: SchemaBody
  n_entities?: number
  created_at?: string
}

export interface SchemaReport {
  type: string
  checked: number
  invalid: number
  items: { id: string; name: string; errors: { field: string; message: string }[] }[]
}

export const KIND_LABEL: Record<FieldKind, string> = {
  text: '文本',
  longtext: '长文本',
  number: '数字',
  enum: '单选',
  multi: '多选',
  bool: '是非',
  ref: '引用',
}
export const KINDS = Object.keys(KIND_LABEL) as FieldKind[]
