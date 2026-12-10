from devops_mcp.errors import DevOpsMCPError, ErrorCode


def test_string_form_leads_with_stable_code_for_clients() -> None:
    error = DevOpsMCPError(ErrorCode.PATH_OUTSIDE_ROOT, "Path 'x' is outside the project root.")
    assert str(error) == "PATH_OUTSIDE_ROOT: Path 'x' is outside the project root."
    assert error.code is ErrorCode.PATH_OUTSIDE_ROOT
