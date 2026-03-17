from fastapi import APIRouter, Depends

from app.api.dependencies import get_runtime
from app.api.schemas import ToolResponse
from app.application.bootstrap import ApplicationRuntime

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])


@router.get("", response_model=list[ToolResponse])
def list_tools(runtime: ApplicationRuntime = Depends(get_runtime)) -> list[ToolResponse]:
    tools = runtime.tool_service.list_tools()
    return [ToolResponse.model_validate(tool) for tool in tools]

