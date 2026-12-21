// 仅转换界面显示文本，底层枚举值和接口字段保持不变。
export const ROLE_LABELS: Readonly<Record<string, string>> = {
  system_admin: '系统管理员',
  submission_operator: '投稿操作员',
  reviewer: '审稿人',
  author: '作者',
  auditor: '审计员',
}

export const PERMISSION_LABELS: Readonly<Record<string, string>> = {
  'manuscript:read': '查看稿件',
  'manuscript:create': '创建稿件',
  'manuscript:update': '更新稿件',
  'manuscript:file:manage': '管理稿件文件',
  'author:profile:read': '查看作者资料',
  'author:email:read': '查看作者邮箱',
  'author:phone:read': '查看作者电话',
  'author:address:read': '查看作者地址',
  'author:profile:update': '更新作者资料',
  'account:register': '注册账号',
}

export const AUTHOR_STATUS_LABELS: Readonly<Record<string, string>> = {
  active: '启用',
  inactive: '停用',
}

export const AUTHOR_GENDER_LABELS: Readonly<Record<string, string>> = {
  male: '男',
  female: '女',
  other: '其他',
}

export const MANUSCRIPT_STATUS_LABELS: Readonly<Record<string, string>> = {
  draft: '草稿',
  active: '进行中',
  archived: '已归档',
}

export const IMPORT_JOB_STATUS_LABELS: Readonly<Record<string, string>> = {
  PENDING: '等待执行',
  PROCESSING: '解析中',
  AWAITING_REVIEW: '待复核',
  FAILED: '执行失败',
}

export const IMPORT_JOB_STEP_LABELS: Readonly<Record<string, string>> = {
  UPLOADED: '已上传',
  EXTRACTING: '解压中',
  ANALYZING: '内容分析中',
  REVIEW_REQUIRED: '等待人工复核',
  RETRY_QUEUED: '等待重试',
  ANALYSIS_FAILED: '分析失败',
}

export const SUBMISSION_STATUS_LABELS: Readonly<Record<string, string>> = {
  planned: '候选',
  preparing: '准备中',
  awaiting_confirmation: '待确认',
  submitted: '已投稿',
  under_review: '审稿中',
  revision_requested: '待修改',
  submission_unknown: '结果待核查',
  accepted: '已录用',
  rejected: '已拒稿',
  withdrawn: '已撤稿',
  cancelled: '已取消',
}

export const SUBMISSION_TASK_STATUS_LABELS: Readonly<Record<string, string>> = {
  PENDING: '等待执行',
  PROCESSING: '正在自动准备',
  NEEDS_SUBMISSION_CONFIRMATION: '等待最终确认',
  NEEDS_MANUAL_ACTION: '需要人工处理',
  SUCCEEDED: '已提交成功',
  FAILED: '执行失败',
  CANCELLED: '已取消',
}

export const SUBMISSION_TASK_STEP_LABELS: Readonly<Record<string, string>> = {
  CLAIMED: '已领取任务',
  RETRY_REQUESTED: '已请求重试',
  MANUAL_ACTION_RESUMED: '已人工恢复执行',
  RETRY_WAIT: '等待重试',
  FAILED: '执行失败',
  CANCELLED: '已取消',
  AWAITING_FINAL_SUBMIT_CONFIRMATION: '等待人工确认最终提交',
  FINAL_SUBMIT_AUTHORIZED: '最终提交已授权',
  FINAL_SUBMIT_STARTED: '正在执行最终提交',
  SUBMITTED: '已提交成功',
  SUBMISSION_UNKNOWN: '投稿结果待核查',
  RECONCILED_SUBMITTED: '人工核查确认已提交',
  RECONCILED_NOT_SUBMITTED: '人工核查确认未提交',
  ACCOUNT_LOGIN_FAILED: '账号登录失败',
  WAITING_FOR_ACCOUNT_REGISTRATION: '等待账号注册/验证',
  ACCOUNT_REGISTRATION_RECHECK_REQUIRED: '账号注册状态待复核',
  AUTHENTICATE: '正在登录投稿账号',
  START_OR_RESTORE_DRAFT: '正在创建或恢复投稿草稿',
  EDIT_METADATA: '正在填写稿件信息',
  EDIT_AUTHORS: '正在填写作者信息',
  UPLOAD_FILES: '正在上传并核对文件',
  ADDITIONAL_REQUIREMENTS: '正在处理期刊附加要求',
  REVIEW: '正在核对投稿页面',
  HANDOFF_DATA_INCOMPLETE: '缺少投稿所需资料',
  HANDOFF_FORM_CHANGED: '投稿页面需要人工复核',
  HANDOFF_CAPTCHA: '需要人工完成验证码',
  HANDOFF_MFA: '需要人工完成多因素验证',
  HANDOFF_TERMS_NOT_AUTHORIZED: '需要人工确认声明或条款',
  HANDOFF_TRUST_EXPANSION_REQUIRED: '需要确认额外受信域名',
  HANDOFF_AMBIGUOUS_MAPPING: '字段或选项需要人工确认',
}

export const SUBMISSION_HISTORY_SOURCE_LABELS: Readonly<Record<string, string>> = {
  automation: '自动流程',
  manual: '人工更新',
  reconciliation: '人工核查',
}

export const MANUSCRIPT_LANGUAGE_LABELS: Readonly<Record<string, string>> = {
  en: '英语',
  zh: '中文',
}

export const AUTHORIZATION_STATUS_LABELS: Readonly<Record<string, string>> = {
  not_yet_active: '尚未生效',
  active: '生效中',
  expired: '已过期',
  revoked: '已撤销',
  inactive_subject: '授权对象已停用',
}

export const EMAIL_PURPOSE_LABELS: Readonly<Record<string, string>> = {
  communication: '通讯',
  registration: '注册',
  backup: '备用',
  institutional: '机构邮箱',
}

export const EMAIL_VERIFICATION_LABELS: Readonly<Record<string, string>> = {
  unverified: '未验证',
  verified: '已验证',
}

export const EMAIL_AUTHORIZATION_LABELS: Readonly<Record<string, string>> = {
  unconfirmed: '未确认',
  authorized: '已授权',
  revoked: '已撤销',
}

export const FILE_TYPE_LABELS: Readonly<Record<string, string>> = {
  main_manuscript: '稿件正文',
  title_page: '标题页',
  anonymous_manuscript: '匿名稿件',
  abstract: '摘要',
  figure: '图',
  table: '表',
  supplement: '补充材料',
  cover_letter: '投稿信',
  declaration: '声明',
  conflict_of_interest: '利益冲突声明',
  author_contribution: '作者贡献声明',
  ethics_statement: '伦理声明',
  ethics_evidence: '伦理证明',
  permission: '版权许可',
  permission_evidence: '版权许可证明',
  highlights: '亮点',
  graphical_abstract: '图文摘要',
  reviewer_suggestion: '审稿人建议',
  other: '其他',
}

export const FILE_INTEGRITY_LABELS: Readonly<Record<string, string>> = {
  normal: '正常',
  missing: '文件缺失',
  hash_mismatch: '哈希不匹配',
}

export const FILE_SCAN_LABELS: Readonly<Record<string, string>> = {
  not_scanned: '未扫描',
  pending: '待扫描',
  scanning: '扫描中',
  clean: '未检出威胁',
  infected: '已检出威胁',
  quarantined: '已隔离',
  failed: '扫描失败',
}

export const AUDIT_CATEGORY_LABELS: Readonly<Record<string, string>> = {
  authentication: '身份认证',
  authorization: '授权',
  business: '业务操作',
  sensitive_access: '敏感访问',
}

export const AUDIT_RESULT_LABELS: Readonly<Record<string, string>> = {
  success: '成功',
  failure: '失败',
}

export const AUDIT_ACTOR_LABELS: Readonly<Record<string, string>> = {
  user: '用户',
  system: '系统',
  anonymous: '匿名用户',
}

export const AUDIT_TARGET_LABELS: Readonly<Record<string, string>> = {
  user: '用户',
  author: '作者',
  author_email: '作者邮箱',
  institution: '机构',
  author_institution: '作者机构关联',
  author_authorization: '作者授权',
  manuscript: '稿件',
  manuscript_version: '稿件版本',
  manuscript_file: '稿件文件',
  publisher: '出版商',
  journal_platform: '期刊平台',
  journal: '期刊',
}

export const PLATFORM_STATUS_LABELS: Readonly<Record<string, string>> = {
  active: '启用',
  needs_review: '待审核',
  disabled: '已停用',
}

export const RESOURCE_KIND_LABELS: Readonly<Record<string, string>> = {
  publisher: '出版商',
  platform: '平台',
  journal: '期刊',
}

export function displayText(labels: Readonly<Record<string, string>>, value: string): string {
  return labels[value] ?? value
}
