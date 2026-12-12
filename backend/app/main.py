import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1 import (
    audit,
    auth,
    authorizations,
    authors,
    dashboard,
    files,
    identification,
    journals,
    manuscripts,
    manuscript_documents,
    manuscript_imports,
    readiness,
    registration,
    users,
)
from app.api.v1.deps import first_password_gate, get_request_id
from app.core.config import get_settings
from app.core.errors import AppError
from app.services.auth import LoginRateLimiter

logger = logging.getLogger(__name__)

_OPENAPI_SUMMARIES = {
    "health": "服务健康检查",
    "readiness": "数据库就绪检查",
    "login": "用户登录",
    "logout": "用户退出登录",
    "me": "获取当前用户",
    "get_csrf": "获取 CSRF（跨站请求伪造）防护令牌",
    "change_password": "修改密码",
    "search_publishers": "搜索出版社候选",
    "publisher_options": "获取出版社下拉选项",
    "journal_options": "获取期刊下拉选项",
    "search_journals": "搜索期刊候选",
    "identify_journal": "创建期刊网络识别任务",
    "confirm_identity": "人工确认期刊身份",
    "retry_task": "重试失败的识别任务",
    "cancel_task": "取消识别任务",
    "confirm_task_candidate": "确认网络识别候选",
    "list_submission_portals": "获取期刊投稿入口与证据",
    "list_registration_publishers": "获取注册出版社支持列表",
    "create_manuscript_import": "上传并创建稿件压缩包导入任务",
    "get_manuscript_import": "获取稿件压缩包导入任务",
    "cancel_manuscript_import": "取消稿件压缩包导入任务",
    "retry_manuscript_import": "重试稿件压缩包导入任务",
    "get_manuscript_import_review": "获取压缩包拆分与元数据审核信息",
    "update_manuscript_import_item": "审核压缩包成员分类",
    "update_manuscript_metadata_candidate": "审核稿件元数据候选",
    "confirm_manuscript_import": "确认压缩包导入并创建文档生成任务",
    "generate_manuscript_documents": "按导入材料生成所需稿件 DOCX 文档",
    "list_manuscript_documents": "获取稿件文档及格式列表",
    "cancel_manuscript_generation": "取消文档生成任务",
    "retry_manuscript_generation": "重试文档生成任务",
    "get_manuscript_generation": "获取文档生成任务状态",
    "get_manuscript_document": "获取逻辑文档详情",
    "update_manuscript_document": "编辑并创建逻辑文档新版本",
    "approve_manuscript_document": "批准文档并生成正式版",
    "regenerate_manuscript_document": "重新生成逻辑文档版本",
    "list_registration_journals": "获取出版社可注册期刊",
    "configure_registration_publisher": "配置出版社注册支持",
    "list_registration_adapters": "获取注册平台适配器",
    "create_registration_task": "创建注册任务",
    "list_registration_tasks": "获取注册任务列表",
    "get_registration_task": "获取注册任务详情",
    "cancel_registration_task": "取消注册任务",
    "retry_registration_task": "重试注册任务",
    "get_registration_handoff": "获取注册任务人工接管信息",
    "resume_registration_task": "恢复人工接管后的注册任务",
    "update_registration_portal": "配置注册入口适配器与状态",
    "create_registration_portal": "人工核验并创建投稿入口",
    "list_publisher_accounts": "获取出版社账号列表",
    "get_task": "查询识别任务",
    "list_users": "获取用户列表",
    "create_user": "创建用户",
    "get_user": "获取用户详情",
    "update_user": "更新用户",
    "reset_user_password": "重置用户密码",
    "list_authors": "获取作者列表",
    "create_author": "创建作者",
    "get_author": "获取作者详情",
    "update_author": "更新作者",
    "delete_author": "删除作者",
    "list_emails": "获取作者邮箱列表",
    "create_email": "添加作者邮箱",
    "update_email": "更新作者邮箱",
    "delete_email": "删除作者邮箱",
    "list_institutions": "获取机构列表",
    "create_institution": "创建机构",
    "get_institution": "获取机构详情",
    "update_institution": "更新机构",
    "delete_institution": "删除机构",
    "list_author_institutions": "获取作者机构关联列表",
    "create_author_institution": "创建作者机构关联",
    "update_author_institution": "更新作者机构关联",
    "delete_author_institution": "删除作者机构关联",
    "list_authorizations": "获取作者授权列表",
    "create_authorization": "创建作者授权",
    "get_authorization": "获取作者授权详情",
    "update_authorization": "更新作者授权",
    "revoke_authorization": "撤销作者授权",
    "list_manuscripts": "获取稿件列表",
    "create_manuscript": "创建稿件",
    "get_manuscript": "获取稿件详情",
    "update_manuscript": "更新稿件",
    "delete_manuscript": "永久删除稿件及关联数据库记录",
    "list_manuscript_authors": "获取稿件署名作者",
    "replace_manuscript_authors": "替换稿件署名作者",
    "list_manuscript_versions": "获取稿件版本列表",
    "create_manuscript_version": "创建稿件版本",
    "get_manuscript_version": "获取稿件版本详情",
    "list_files": "获取稿件版本文件列表",
    "upload_file": "上传稿件文件",
    "get_file": "获取文件元数据",
    "download_file": "下载文件",
    "delete_file": "删除文件",
    "list_publishers": "获取出版商列表",
    "create_publisher": "创建出版商",
    "get_publisher": "获取出版商详情",
    "update_publisher": "更新出版商",
    "delete_publisher": "删除出版商",
    "list_platforms": "获取期刊平台列表",
    "create_platform": "创建期刊平台",
    "get_platform": "获取期刊平台详情",
    "update_platform": "更新期刊平台",
    "delete_platform": "删除期刊平台",
    "list_journals": "获取期刊列表",
    "create_journal": "创建期刊",
    "get_journal": "获取期刊详情",
    "update_journal": "更新期刊",
    "delete_journal": "删除期刊",
    "dashboard_summary": "获取仪表盘摘要",
    "list_audit_logs": "获取审计日志列表",
    "get_audit_log": "获取审计日志详情",
}
_OPENAPI_TAGS = (
    {"name": "authentication", "description": "用户身份认证、会话和密码管理。"},
    {"name": "users", "description": "系统管理员用户、角色和密码管理。"},
    {"name": "identification", "description": "出版社与期刊身份候选识别和人工确认。"},
    {"name": "authors", "description": "作者资料、邮箱和机构关联管理。"},
    {"name": "manuscripts", "description": "稿件元数据、署名作者和版本管理。"},
    {"name": "files", "description": "稿件文件上传、下载和完整性管理。"},
    {"name": "authorizations", "description": "作者数据访问授权管理。"},
    {"name": "journals", "description": "出版商、期刊平台和期刊资料管理。"},
    {"name": "registration", "description": "注册目标、任务、出版社账号和受控配置管理。"},
    {"name": "dashboard", "description": "个人仪表盘统计与近期操作。"},
    {"name": "audit", "description": "操作审计日志查询。"},
    {"name": "health", "description": "服务健康与数据库就绪检查。"},
)
_OPENAPI_FIELD_TITLES = {
    "Origin": "请求来源",
    "X-CSRF-Token": "CSRF 防护令牌",
    "absolute_expires_at": "绝对过期时间",
    "abstract": "摘要",
    "action": "操作",
    "actor_type": "操作者类型",
    "actor_user_id": "操作用户 ID",
    "address_line1": "地址行 1",
    "address_line2": "地址行 2",
    "affiliation_zh": "中文单位",
    "affiliation_en": "英文单位",
    "biography_zh": "中文简介",
    "biography_en": "英文简介",
    "birth_date": "出生年月或日期",
    "gender": "性别",
    "ethnicity_zh": "民族（中文）",
    "ethnicity_en": "民族（英文）",
    "native_place_zh": "籍贯（中文）",
    "native_place_en": "籍贯（英文）",
    "degree_zh": "学位（中文）",
    "degree_en": "学位（英文）",
    "professional_title_zh": "职称（中文）",
    "professional_title_en": "职称（英文）",
    "research_areas_zh": "研究方向列表（中文）",
    "research_areas_en": "研究方向列表（英文）",
    "after_summary": "变更后摘要",
    "alternate_names": "别名列表",
    "english_display_name": "英文署名",
    "primary_email": "主邮箱",
    "registration_password": "投稿平台注册密码",
    "registration_password_set": "是否已设置投稿平台注册密码",
    "email_authorized": "是否授权邮箱用于注册",
    "email_verification_status": "邮箱验证状态",
    "email_authorization_status": "邮箱授权状态",
    "draft": "解析草稿",
    "article_type": "文章类型",
    "article_types": "文章类型列表",
    "author_count": "作者数量",
    "author_guidelines_url": "作者指南 URL",
    "author_id": "作者 ID",
    "authorization_id": "授权 ID",
    "already_registered": "是否已注册",
    "authorization_status": "授权状态",
    "authors": "作者列表",
    "before_summary": "变更前摘要",
    "category": "类别",
    "change_note": "变更说明",
    "city": "城市",
    "code": "代码",
    "confirm_authorship_change": "确认署名变更",
    "confirm_email_binding": "确认邮箱绑定",
    "confirm_identity_change": "确认身份变更",
    "conflict_of_interest_statement": "利益冲突声明",
    "acknowledgements": "致谢",
    "author_contributions": "作者贡献",
    "clinical_trial_number": "临床实验编号（医学）",
    "funding_number": "基金编号",
    "funding_name": "基金名称",
    "publication_statement": "出版声明",
    "country_code": "国家或地区代码",
    "created_at": "创建时间",
    "created_by": "创建用户 ID",
    "created_from": "创建时间起始",
    "created_to": "创建时间截止",
    "csrf_token": "CSRF 令牌",
    "current_password": "当前密码",
    "current_version_file_count": "当前版本文件数量",
    "current_version_id": "当前版本 ID",
    "data_availability_statement": "数据可用性声明",
    "department": "部门",
    "description": "描述",
    "detail": "详情",
    "display_name": "显示名称",
    "display_order": "显示顺序",
    "eissn": "eISSN（电子国际标准连续出版物号）",
    "email": "邮箱",
    "email_id": "邮箱 ID",
    "mailbox_email": "注册邮箱",
    "masked_email": "脱敏邮箱",
    "imap_host": "IMAP 主机",
    "imap_port": "IMAP 端口",
    "use_tls": "使用 TLS",
    "provider": "服务商",
    "last_used_at": "最近使用时间",
    "error_code": "错误代码",
    "error_message": "错误信息",
    "ethics_statement": "伦理声明",
    "evidence_ref": "证据引用",
    "expiring_authorization_count": "即将到期授权数量",
    "extension": "文件扩展名",
    "family_name": "姓",
    "file": "文件",
    "archive": "稿件压缩包",
    "file_family_id": "文件族 ID",
    "file_id": "文件 ID",
    "file_type": "文件类型",
    "file_version": "文件版本",
    "funding_statement": "资助声明",
    "given_name": "名",
    "id": "资源 ID",
    "idle_expires_at": "空闲会话过期时间",
    "institution_id": "机构 ID",
    "institution_name": "机构名称",
    "institution_type": "机构类型",
    "integrity_status": "完整性状态",
    "internal_number": "内部编号",
    "is_corresponding": "是否通讯作者",
    "is_current": "是否当前机构",
    "is_primary": "是否主要邮箱",
    "issn": "ISSN（国际标准连续出版物号）",
    "items": "记录列表",
    "journal_id": "期刊 ID",
    "key": "键",
    "keywords": "关键词",
    "label": "标签",
    "language": "语言",
    "last_login_at": "最近登录时间",
    "link_id": "关联 ID",
    "loc": "位置",
    "log_id": "日志 ID",
    "manuscript_count": "稿件数量",
    "manuscript_id": "稿件 ID",
    "manuscript_version_id": "稿件版本 ID",
    "generation_job_id": "文档生成任务 ID",
    "documents_url": "文档列表地址",
    "target_document_id": "目标逻辑文档 ID",
    "document_id": "逻辑文档 ID",
    "content": "结构化文档内容",
    "content_hash": "内容 SHA-256",
    "template_version": "模板版本",
    "validation_issues": "文档校验问题",
    "logical_version": "逻辑版本号",
    "parent_id": "父文档 ID",
    "approved_by": "批准用户 ID",
    "approved_at": "批准时间",
    "renditions": "文档格式文件列表",
    "renderer_version": "渲染器版本",
    "rendition_kind": "草稿或正式版",
    "expected_version": "预期逻辑版本",
    "expected_content_hash": "预期内容 SHA-256",
    "format": "文件格式",
    "include_history": "是否包含历史版本",
    "metadata_snapshot": "元数据快照",
    "middle_name": "中间名",
    "mime_type": "MIME 类型",
    "msg": "消息",
    "must_change_password": "是否必须修改密码",
    "name": "名称",
    "new_password": "新密码",
    "normalized_email": "规范化邮箱",
    "notes": "备注",
    "orcid": "ORCID（开放研究者与贡献者标识）",
    "order": "排序方向",
    "original_filename": "原始文件名",
    "owner_author_id": "所有者作者 ID",
    "page": "页码",
    "page_size": "每页数量",
    "active_only": "仅返回待处理任务",
    "mode": "模式",
    "password": "密码",
    "set": "是否已保存",
    "password_confirmation": "确认密码",
    "match_reasons": "匹配原因",
    "conflict_reason": "冲突原因",
    "task_type": "任务类型",
    "task_id": "任务 ID",
    "job_id": "稿件导入任务 ID",
    "item_id": "压缩包成员 ID",
    "candidate_id": "元数据候选 ID",
    "attempt_count": "已尝试次数",
    "completed_at": "完成时间",
    "progress": "进度",
    "expected_updated_at": "预期更新时间",
    "confirmation_note": "确认说明",
    "publisher_name": "出版社名称",
    "author_name": "作者姓名",
    "journal_name": "期刊名称",
    "registration_email": "注册账号邮箱",
    "last_activity_at": "最近活动时间",
    "success_count": "成功次数",
    "failed_count": "失败次数",
    "cancelled_count": "取消次数",
    "total_count": "任务总数",
    "primary_domain": "主要官方域名",
    "idempotency_key": "幂等键",
    "candidates": "候选列表",
    "candidate_key": "候选键",
    "confidence": "置信度",
    "content_sha256": "内容 SHA-256",
    "evidence": "证据列表",
    "evidence_summary": "证据摘要",
    "http_status": "HTTP 状态码",
    "platform_code": "平台代码",
    "platform_confidence": "平台识别置信度",
    "portal_original_url": "入口原始 URL",
    "portal_verification_status": "入口验证状态",
    "portal_access_status": "入口访问状态",
    "original_url": "原始 URL",
    "final_url": "最终 URL",
    "access_status": "访问状态",
    "redirect_chain": "重定向链",
    "retryable": "是否可重试",
    "source_type": "来源类型",
    "sources": "来源列表",
    "stage": "当前阶段",
    "warnings": "警告列表",
    "warning_fields": "需要人工复核的字段列表",
    "identity_status": "身份状态",
    "verified_at": "核验时间",
    "aliases": "别名列表",
    "details": "详细信息",
    "message": "消息",
    "limit": "返回数量上限",
    "permission": "权限",
    "permissions": "权限列表",
    "phone_country_code": "电话国家代码",
    "phone_number": "电话号码",
    "position": "署名位置",
    "position_title": "职位名称",
    "postal_code": "邮政编码",
    "publisher_id": "出版商 ID",
    "purpose": "用途",
    "reason": "原因",
    "recent_operations": "近期操作",
    "region": "省、州或地区",
    "request_id": "请求 ID",
    "requirements": "投稿要求",
    "requirements_source_url": "投稿要求来源 URL",
    "requirements_verified_at": "投稿要求核验时间",
    "result": "结果",
    "reviewed_at": "审核时间",
    "reviewed_by": "审核用户 ID",
    "revoked_at": "撤销时间",
    "roles": "角色列表",
    "scan_status": "扫描状态",
    "scope": "适用范围",
    "sha256": "SHA-256 校验值",
    "size_bytes": "文件大小（字节）",
    "sort": "排序字段",
    "source_url": "来源 URL",
    "status": "状态",
    "subject_categories": "学科类别",
    "subject_field": "学科领域",
    "submission_url": "投稿 URL",
    "target_id": "目标 ID",
    "target_type": "目标类型",
    "title": "标题",
    "url": "来源 URL",
    "total": "总记录数",
    "type": "错误类型",
    "updated_at": "更新时间",
    "uploaded_by": "上传用户 ID",
    "user": "用户信息",
    "user_id": "用户 ID",
    "username": "用户名",
    "users": "用户列表",
    "valid_from": "生效时间",
    "valid_to": "失效时间",
    "validity_status": "有效期状态",
    "value": "值",
    "verification_status": "验证状态",
    "version_id": "版本 ID",
    "version_number": "版本号",
    "website_url": "网站 URL",
    "adapter_code": "适配器代码",
    "adapter_name": "适配器名称",
    "adapter_version": "适配器版本",
    "adapter_support_status": "适配器支持状态",
    "adapter_allowed_domains": "适配器允许的域名列表",
    "adapter_capability_config": "适配器能力配置",
    "adapter_last_verified_at": "适配器最近验收时间",
    "adapter_verification_notes": "适配器验收说明",
    "current_step": "当前注册步骤",
    "entity_type": "实体类型",
    "field_path": "元数据字段路径",
    "value_json": "候选值",
    "original_value_json": "原始候选值",
    "source_anchor": "来源位置",
    "matched_author_id": "匹配作者 ID",
    "review_status": "审核状态",
    "review_note": "审核备注",
    "duplicate_group": "重复文件组 ID",
    "parsed_summary": "解析安全摘要",
    "requires_main_selection": "是否需要选择主稿件",
    "blocking_issues": "阻塞问题列表",
    "blocking": "是否阻塞正式导出",
    "sensitive_message": "敏感信息提示",
    "safe_for_review": "是否允许在审核界面显示",
    "member_name": "压缩包成员路径",
    "sensitive": "是否包含敏感信息",
    "kind": "类型",
    "job": "导入任务",
    "disabled_reason": "停用原因",
    "official_domains": "官方域名列表",
    "portal_id": "投稿入口 ID",
    "publisher_code": "出版社代码",
    "registered_at": "注册完成时间",
    "support_level": "支持级别",
    "support_status": "支持状态",
    "task_status": "注册任务状态",
    "verification_notes": "验收说明",
    "verification_confirmed": "已人工核验确认",
    "browser_handoff_id": "浏览器人工接管 ID",
    "manual_url": "人工处理页面 URL",
    "resumable": "是否可恢复执行",
}
_OPENAPI_COMPONENT_TITLES = {
    "MailboxAuthorizationCreate": "邮箱授权创建请求",
    "MailboxAuthorizationListResponse": "邮箱授权列表响应",
    "MailboxAuthorizationResponse": "邮箱授权响应",
    "ManualBrowserResponse": "人工浏览器启动响应",
    "AlternateName": "作者别名",
    "AuditLogResponse": "审计日志响应",
    "AuthorCreate": "作者创建请求",
    "AuthorInstitutionLinkCreate": "作者机构关联创建请求",
    "AuthorInstitutionLinkResponse": "作者机构关联响应",
    "AuthorInstitutionLinkUpdate": "作者机构关联更新请求",
    "AuthorResponse": "作者响应",
    "AuthorProfileImportDraft": "作者资料导入草稿",
    "AuthorProfileImportResponse": "作者资料导入响应",
    "AuthorProfileCreate": "完整作者资料创建请求",
    "AuthorProfileUpdate": "完整作者资料更新请求",
    "AuthorProfileResponse": "完整作者资料响应",
    "Body_parse_author_profile_import_api_v1_author_profile_imports_parse_post": "作者资料 Word 导入请求",
    "AuthorRegistrationPasswordSet": "作者注册密码设置请求",
    "AuthorRegistrationPasswordStatus": "作者注册密码状态",
    "AuthorRegistrationPasswordReveal": "作者注册密码查看响应",
    "AuthorUpdate": "作者更新请求",
    "AuthorizationCreate": "授权创建请求",
    "AuthorizationAuthorOption": "授权作者选项",
    "AuthorizationUserOption": "授权用户选项",
    "AuthorizationOptionsResponse": "授权选项响应",
    "AuthorizationResponse": "授权响应",
    "AuthorizationRevokeRequest": "授权撤销请求",
    "AuthorizationUpdate": "授权更新请求",
    "Body_upload_file_api_v1_manuscripts__manuscript_id__versions__version_id__files_post": "稿件文件上传请求",
    "ChangePasswordRequest": "修改密码请求",
    "CsrfResponse": "CSRF 令牌响应",
    "DashboardSummary": "仪表盘摘要",
    "EmailBindingConfirmation": "邮箱绑定确认",
    "EmailCreate": "邮箱创建请求",
    "EmailResponse": "邮箱响应",
    "EmailUpdate": "邮箱更新请求",
    "ErrorResponse": "错误响应",
    "FileResponse": "文件响应",
    "HTTPValidationError": "HTTP 请求校验错误",
    "HealthResponse": "健康检查响应",
    "InstitutionCreate": "机构创建请求",
    "InstitutionResponse": "机构响应",
    "InstitutionSummaryResponse": "机构摘要响应",
    "InstitutionUpdate": "机构更新请求",
    "JournalCreate": "期刊创建请求",
    "JournalRequirement": "期刊投稿要求",
    "JournalResponse": "期刊响应",
    "JournalUpdate": "期刊更新请求",
    "LoginRequest": "登录请求",
    "LoginResponse": "登录响应",
    "PublisherCandidate": "出版社候选",
    "PublisherOption": "出版社下拉选项",
    "PublisherOptionsResponse": "出版社下拉选项响应",
    "JournalOption": "期刊下拉选项",
    "JournalOptionsResponse": "期刊下拉选项响应",
    "PublisherSearchResponse": "出版社候选搜索响应",
    "JournalCandidate": "期刊候选",
    "IdentifyRequest": "期刊识别请求",
    "IdentifyResponse": "期刊识别响应",
    "JournalSearchResponse": "期刊候选搜索响应",
    "ConfirmIdentityRequest": "期刊身份确认请求",
    "ConfirmCandidateRequest": "任务候选确认请求",
    "DiscoveryCandidate": "网络识别候选",
    "EvidenceSummary": "来源证据摘要",
    "SubmissionPortalResponse": "投稿入口响应",
    "SubmissionPortalListResponse": "投稿入口列表响应",
    "TaskResponse": "识别任务响应",
    "ManuscriptAuthorInput": "稿件署名作者输入",
    "ManuscriptAuthorResponse": "稿件署名作者响应",
    "ManuscriptAuthorsUpdate": "稿件署名作者更新请求",
    "ManuscriptCreate": "稿件创建请求",
    "ManuscriptResponse": "稿件响应",
    "ManuscriptSnapshot": "稿件快照",
    "ManuscriptUpdate": "稿件更新请求",
    "ManuscriptVersionCreate": "稿件版本创建请求",
    "ManuscriptVersionResponse": "稿件版本响应",
    "Page_AuditLogResponse_": "审计日志分页响应",
    "Page_AuthorInstitutionLinkResponse_": "作者机构关联分页响应",
    "Page_AuthorResponse_": "作者分页响应",
    "Page_AuthorizationResponse_": "授权分页响应",
    "Page_EmailResponse_": "邮箱分页响应",
    "Page_FileResponse_": "文件分页响应",
    "Page_ImportJobResponse_": "稿件压缩包导入任务分页响应",
    "Page_InstitutionSummaryResponse_": "机构摘要分页响应",
    "Page_JournalResponse_": "期刊分页响应",
    "Page_ManuscriptResponse_": "稿件分页响应",
    "Page_ManuscriptVersionResponse_": "稿件版本分页响应",
    "Page_ManagedUserResponse_": "用户分页响应",
    "Page_PublisherResponse_": "出版商分页响应",
    "PublisherCreate": "出版商创建请求",
    "PublisherResponse": "出版商响应",
    "PublisherUpdate": "出版商更新请求",
    "PublisherSupportConfig": "出版社注册支持配置请求",
    "PublisherSupportResponse": "出版社注册支持响应",
    "PublisherSupportListResponse": "出版社注册支持列表响应",
    "RegistrationPortalUpdate": "注册入口配置更新请求",
    "RegistrationPortalCreate": "人工核验投稿入口创建请求",
    "ManualRegistrationConfirmRequest": "人工确认注册完成请求",
    "ImportJobResponse": "稿件压缩包导入任务响应",
    "Body_create_manuscript_import_api_v1_manuscript_imports_post": "稿件压缩包导入请求",
    "ImportReviewResponse": "稿件导入审核响应",
    "ImportItemReviewResponse": "压缩包成员审核响应",
    "MetadataCandidateReviewResponse": "稿件元数据候选审核响应",
    "ReviewItemUpdate": "压缩包成员审核请求",
    "ReviewCandidateUpdate": "稿件元数据候选审核请求",
    "ConfirmImportResponse": "稿件压缩包确认导入响应",
    "ImportItemKind": "压缩包成员类型",
    "ReviewStatus": "审核状态枚举",
    "DocumentType": "投稿文档类型",
    "DocumentStatus": "投稿文档状态",
    "RenditionFormat": "文档格式",
    "RenditionKind": "文档草稿或正式版类型",
    "DocumentGenerationRequest": "稿件文档生成请求",
    "DocumentUpdateRequest": "逻辑文档内容更新请求",
    "DocumentVersionAction": "逻辑文档版本操作请求",
    "GenerationJobResponse": "文档生成任务响应",
    "RenditionResponse": "文档格式文件响应",
    "ManuscriptDocumentResponse": "逻辑文档响应",
    "DocumentListResponse": "逻辑文档列表响应",
    "DocumentIssue": "文档校验问题",
    "RegistrationHandoffResponse": "注册任务人工接管信息响应",
    "RegistrationTaskCreate": "注册任务创建请求",
    "RegistrationTaskResponse": "注册任务响应",
    "Page_RegistrationTaskResponse_": "注册任务分页响应",
    "RegistrationAccountItem": "注册账号响应",
    "Page_RegistrationAccountItem_": "注册账号分页响应",
    "RecentOperation": "近期操作",
    "UserResponse": "用户响应",
    "UserCreate": "用户创建请求",
    "UserUpdate": "用户更新请求",
    "UserPasswordReset": "用户密码重置请求",
    "ManagedUserResponse": "用户管理响应",
    "ValidationError": "校验错误详情",
}
_OPENAPI_RESPONSE_DESCRIPTIONS = {
    "200": "请求成功",
    "201": "创建成功",
    "202": "已接受处理",
    "204": "操作成功，无返回内容",
    "400": "请求格式错误",
    "401": "未通过身份认证",
    "403": "当前用户无权执行此操作",
    "404": "资源不存在",
    "405": "请求方法不受支持",
    "409": "资源状态冲突",
    "413": "文件超过大小限制",
    "415": "文件类型或内容不受支持",
    "422": "请求参数校验失败",
    "429": "请求尝试次数过多",
    "500": "服务器内部错误",
    "503": "数据库暂不可用",
}
_HTTP_ERROR_MESSAGES = {
    "Bad Request": "请求格式错误",
    "Unauthorized": "未通过身份认证",
    "Forbidden": "当前用户无权执行此操作",
    "Not Found": "资源不存在",
    "Method Not Allowed": "请求方法不受支持",
    "Conflict": "资源状态冲突",
    "Request Entity Too Large": "文件超过大小限制",
    "Unsupported Media Type": "文件类型或内容不受支持",
    "Unprocessable Entity": "请求参数校验失败",
    "Too Many Requests": "请求尝试次数过多",
    "Service Unavailable": "数据库暂不可用",
}
_VALIDATION_ERROR_MESSAGES = {
    "missing": "缺少必填字段",
    "extra_forbidden": "不允许额外字段",
    "string_too_short": "字符串长度不足",
    "string_too_long": "字符串长度超限",
    "too_short": "列表或值长度不足",
    "too_long": "列表或值长度超限",
    "greater_than": "数值必须大于下限",
    "greater_than_equal": "数值必须大于或等于下限",
    "less_than": "数值必须小于上限",
    "less_than_equal": "数值必须小于或等于上限",
    "multiple_of": "数值必须符合倍数要求",
    "finite_number": "数值必须是有限值",
    "literal_error": "取值不在允许范围内",
    "enum": "取值不在允许范围内",
    "string_pattern_mismatch": "字符串格式不符合要求",
    "string_type": "必须是字符串",
    "int_type": "必须是整数",
    "int_parsing": "必须是有效整数",
    "int_from_float": "必须是有效整数",
    "float_type": "必须是数值",
    "float_parsing": "必须是有效数值",
    "bool_type": "必须是布尔值",
    "bool_parsing": "必须是有效布尔值",
    "list_type": "必须是列表",
    "dict_type": "必须是对象",
    "none_required": "该字段不能为空",
    "uuid_parsing": "UUID 格式无效",
    "uuid_type": "必须是 UUID",
    "datetime_parsing": "日期时间格式无效",
    "datetime_type": "必须是日期时间",
    "date_parsing": "日期格式无效",
    "date_type": "必须是日期",
    "url_parsing": "URL 格式无效",
    "url_type": "必须是 URL",
    "json_invalid": "JSON 格式无效",
    "json_type": "必须是 JSON 值",
    "model_attributes_type": "必须是对象或模型属性",
    "model_type": "必须是有效模型",
}

app = FastAPI(
    title="学术论文投稿代理",
    description="用于管理作者、稿件、文件、期刊资料和访问授权的本地学术论文投稿代理 API。",
    openapi_tags=list(_OPENAPI_TAGS),
)
app.state.login_rate_limiter = LoginRateLimiter()
app.include_router(readiness.router)
app.include_router(auth.router)
app.include_router(authors.router)
app.include_router(manuscripts.router)
app.include_router(manuscript_imports.router)
app.include_router(manuscript_documents.router)
app.include_router(files.router)
app.include_router(authorizations.router)
app.include_router(journals.router)
app.include_router(registration.router)
app.include_router(identification.router)
app.include_router(dashboard.router)
app.include_router(audit.router)
app.include_router(users.router)


def _contains_chinese(value: str) -> bool:
    return any("一" <= character <= "鿿" for character in value)


def _ensure_chinese_openapi_titles(value, location: str = "document") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            item_location = f"{location}.{key}"
            if key == "title" and isinstance(item, str) and not _contains_chinese(item):
                raise RuntimeError(f"OpenAPI 标题未中文化：{item_location}（{item}）")
            _ensure_chinese_openapi_titles(item, item_location)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _ensure_chinese_openapi_titles(item, f"{location}[{index}]")


def custom_openapi():
    if app.openapi_schema is not None:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        tags=app.openapi_tags,
    )
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        summary = _OPENAPI_SUMMARIES.get(route.name)
        if summary is None:
            continue
        for method in route.methods:
            schema["paths"][route.path][method.lower()]["summary"] = summary
    for operations in schema["paths"].values():
        for operation in operations.values():
            for parameter in operation.get("parameters", []):
                title = _OPENAPI_FIELD_TITLES.get(parameter["name"])
                if title is not None and "schema" in parameter:
                    parameter["schema"]["title"] = title
            for status, response in operation.get("responses", {}).items():
                description = _OPENAPI_RESPONSE_DESCRIPTIONS.get(status)
                if description is not None:
                    response["description"] = description
                for media in response.get("content", {}).values():
                    response_schema = media.get("schema", {})
                    if isinstance(response_schema.get("title"), str):
                        response_schema["title"] = "响应数据"
    for component_name, component_schema in schema["components"]["schemas"].items():
        if "title" in component_schema:
            component_schema["title"] = _OPENAPI_COMPONENT_TITLES[component_name]
        for property_name, property_schema in component_schema.get("properties", {}).items():
            title = _OPENAPI_FIELD_TITLES.get(property_name)
            if title is not None and "title" in property_schema:
                property_schema["title"] = title
    _ensure_chinese_openapi_titles(schema)
    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi  # type: ignore[method-assign]
app.middleware("http")(first_password_gate)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = str(uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.code,
            "message": exc.message,
            "request_id": get_request_id(request),
            "details": exc.details,
        },
    )


@app.get("/api/v1/health")
def health():
    return {"status": "ok"}


@app.exception_handler(404)
async def not_found(request: Request, exc):
    return JSONResponse(
        status_code=404,
        content={
            "code": "RESOURCE_NOT_FOUND",
            "message": "资源不存在",
            "request_id": get_request_id(request),
            "details": None,
        },
    )


def _validation_message(error: dict) -> str:
    error_type = str(error.get("type", ""))
    raw_message = str(error.get("msg", ""))
    custom_message = raw_message.removeprefix("Value error, ")
    if custom_message != raw_message and any(
        "一" <= character <= "鿿" for character in custom_message
    ):
        return custom_message
    if error_type == "value_error" and "email address" in raw_message.lower():
        return "邮箱地址格式无效"
    raw_context = error.get("ctx")
    context = raw_context if isinstance(raw_context, dict) else {}
    context_messages = {
        "string_too_short": ("min_length", "字符串长度至少为 {} 个字符"),
        "string_too_long": ("max_length", "字符串长度不能超过 {} 个字符"),
        "too_short": ("min_length", "列表至少包含 {} 项"),
        "too_long": ("max_length", "列表最多包含 {} 项"),
        "greater_than": ("gt", "数值必须大于 {}"),
        "greater_than_equal": ("ge", "数值必须大于或等于 {}"),
        "less_than": ("lt", "数值必须小于 {}"),
        "less_than_equal": ("le", "数值必须小于或等于 {}"),
        "multiple_of": ("multiple_of", "数值必须是 {} 的倍数"),
        "literal_error": ("expected", "取值必须是以下允许值之一：{}"),
        "enum": ("expected", "取值必须是以下允许值之一：{}"),
    }
    constraint = context_messages.get(error_type)
    if constraint is not None:
        context_key, template = constraint
        if context_key in context:
            return template.format(context[context_key])
    return _VALIDATION_ERROR_MESSAGES.get(error_type, "字段值无效")


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    details = [
        {"loc": list(error["loc"]), "message": _validation_message(error)}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "code": "VALIDATION_ERROR",
            "message": "请求参数校验失败",
            "request_id": get_request_id(request),
            "details": details,
        },
    )


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    code = {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "PERMISSION_DENIED",
        405: "METHOD_NOT_ALLOWED",
        409: "CONFLICT",
        413: "FILE_TOO_LARGE",
        415: "UNSUPPORTED_FILE_TYPE",
        422: "VALIDATION_ERROR",
        429: "TOO_MANY_ATTEMPTS",
        503: "DATABASE_UNAVAILABLE",
    }.get(exc.status_code, "HTTP_ERROR")
    detail = str(exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers,
        content={
            "code": code,
            "message": _HTTP_ERROR_MESSAGES.get(detail, detail),
            "request_id": get_request_id(request),
            "details": None,
        },
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.error(
        "未处理的请求异常",
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse(
        status_code=500,
        headers={"X-Request-ID": get_request_id(request)},
        content={
            "code": "INTERNAL_SERVER_ERROR",
            "message": "服务器内部错误",
            "request_id": get_request_id(request),
            "details": None,
        },
    )
