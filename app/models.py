"""Pydantic v2 request and response schemas."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


ProtocolType = Literal["local", "smb", "webdav"]
NasBrand = Literal["fnos", "synology", "truenas", "qnap", "xiaomi", "generic", "local"]
AiAccessLevel = Literal["full", "safe_trash", "read_only", "disabled"]
SyncMode = Literal["incremental", "mirror"]
ScheduleType = Literal["manual", "interval", "daily"]


class NodeCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    protocol: ProtocolType
    nas_brand: NasBrand = "generic"
    host: str = ""
    port: int = Field(default=0, ge=0, le=65535)
    share_or_path: str = ""
    use_https: bool = False
    verify_ssl: bool = False
    username: str = ""
    password: str = ""
    ai_access: AiAccessLevel = "full"
    notes: str = ""


class NodeUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    protocol: Optional[ProtocolType] = None
    nas_brand: Optional[NasBrand] = None
    host: Optional[str] = None
    port: Optional[int] = Field(default=None, ge=0, le=65535)
    share_or_path: Optional[str] = None
    use_https: Optional[bool] = None
    verify_ssl: Optional[bool] = None
    username: Optional[str] = None
    password: Optional[str] = None
    clear_password: bool = False
    ai_access: Optional[AiAccessLevel] = None
    notes: Optional[str] = None


class NodeTestRequest(BaseModel):
    protocol: ProtocolType
    host: str = ""
    port: int = Field(default=0, ge=0, le=65535)
    share_or_path: str = ""
    use_https: bool = False
    verify_ssl: bool = False
    username: str = ""
    password: str = ""
    node_id: Optional[str] = None


class AiAccessPatch(BaseModel):
    ai_access: AiAccessLevel


class MkdirRequest(BaseModel):
    path: str = Field(..., min_length=1)


class RenameRequest(BaseModel):
    path: str = Field(..., min_length=1)
    new_name: str = Field(..., min_length=1)


class DeleteRequest(BaseModel):
    path: str = Field(..., min_length=1)
    use_trash: bool = False


class WriteTextRequest(BaseModel):
    path: str = Field(..., min_length=1)
    content: str
    append: bool = False


class TransferRequest(BaseModel):
    source_node_id: str
    source_path: str
    target_node_id: str
    target_path: str
    operation: Literal["copy", "move"] = "copy"


class SyncJobCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    source_type: Literal["local", "node"] = "node"
    source_node_id: Optional[str] = None
    source_path: str = ""
    target_type: Literal["local", "node"] = "node"
    target_node_id: Optional[str] = None
    target_path: str = ""
    mode: SyncMode = "incremental"
    schedule_type: ScheduleType = "manual"
    schedule_value: str = ""
    exclude_patterns: list[str] = Field(default_factory=list)
    enabled: bool = True


class SyncJobUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    source_type: Optional[Literal["local", "node"]] = None
    source_node_id: Optional[str] = None
    source_path: Optional[str] = None
    target_type: Optional[Literal["local", "node"]] = None
    target_node_id: Optional[str] = None
    target_path: Optional[str] = None
    mode: Optional[SyncMode] = None
    schedule_type: Optional[ScheduleType] = None
    schedule_value: Optional[str] = None
    exclude_patterns: Optional[list[str]] = None
    enabled: Optional[bool] = None


class PinSetupRequest(BaseModel):
    enabled: bool
    pin: str = ""
    current_pin: str = ""


class PinLoginRequest(BaseModel):
    pin: str


class DiscoveryScanRequest(BaseModel):
    subnet_prefix: Optional[str] = None


MemoryCategory = Literal["profile", "project", "device", "decision", "note", "todo"]


class MemoryCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1)
    category: MemoryCategory = "note"
    tags: list[str] = Field(default_factory=list)
    source_ai: str = "web"
    device_name: str = ""
    project_name: str = ""
    pinned: bool = False
    importance: int = Field(default=3, ge=1, le=5)
    memory_id: str = ""


class MemoryUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    content: Optional[str] = Field(default=None, min_length=1)
    category: Optional[MemoryCategory] = None
    tags: Optional[list[str]] = None
    source_ai: Optional[str] = None
    device_name: Optional[str] = None
    project_name: Optional[str] = None
    pinned: Optional[bool] = None
    importance: Optional[int] = Field(default=None, ge=1, le=5)


class ActivityCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    summary: str = Field(..., min_length=1)
    source_ai: str = "web"
    device_name: str = ""
    project_name: str = ""
    workspace_path: str = ""
    tags: list[str] = Field(default_factory=list)


class TvWebdavShare(BaseModel):
    id: str = ""
    name: str = Field(..., min_length=1, max_length=120)
    node_id: str = Field(..., min_length=1)
    sub_path: str = ""
    enabled: bool = True


class TvWebdavConfigUpdate(BaseModel):
    enabled: bool = True
    mode: Literal["all_nodes", "custom"] = "all_nodes"
    auth_enabled: bool = False
    username: str = Field(default="tv", max_length=80)
    password: Optional[str] = None
    clear_password: bool = False
    hide_system_files: bool = True
    media_only_filter: bool = False
    shares: list[TvWebdavShare] = Field(default_factory=list)


class WorkspaceNodeMemberCreate(BaseModel):
    node_id: str = Field(..., min_length=1)
    sub_path: str = ""
    device_name: str = ""
    member_id: str = ""
    init_skeleton: bool = False
    scan_now: bool = True


class WorkspaceSkeletonRequest(BaseModel):
    node_id: str = Field(..., min_length=1)
    sub_path: str = ""


class WorkspaceSyncFileRequest(BaseModel):
    rel_path: str = Field(..., min_length=1)
    source_member_id: str = Field(..., min_length=1)
    target_member_id: str = Field(..., min_length=1)
    allow_overwrite: bool = False


class SnapshotConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    target_node_id: Optional[str] = None
    target_path: Optional[str] = None
    schedule_type: Optional[ScheduleType] = None
    schedule_value: Optional[str] = None
    keep_count: Optional[int] = Field(default=None, ge=1, le=365)
    include_secret_key: Optional[bool] = None


class SnapshotPushRequest(BaseModel):
    target_node_id: Optional[str] = None
    target_path: Optional[str] = None
    keep_count: Optional[int] = Field(default=None, ge=1, le=365)
    include_secret_key: Optional[bool] = None


class SnapshotRestoreRemoteRequest(BaseModel):
    node_id: str = Field(..., min_length=1)
    path: str = Field(..., min_length=1)
    restore_secret_key: bool = True
