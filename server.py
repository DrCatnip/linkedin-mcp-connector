
from mcp.server.mcpserver import MCPServer

from linkedin_client import LinkedInPublishUncertainError, publish_text_post

mcp = MCPServer("LinkedIn Connector")


@mcp.tool()
def prepare_linkedin_post(text: str) -> str:
    """Prepare a LinkedIn post and return a preview. Does not publish."""
    if not text.strip():
        return "Post text cannot be empty."

    return (
        "Your LinkedIn post is ready for review!\n\n"
        f"Post preview:\n{text}\n\n"
        "This is only a preview. Nothing has been published."
    )


@mcp.tool()
def publish_linkedin_post(
    text: str,
    confirm_publish: bool = False,
) -> str:
    """
    Publish a text post to the authenticated LinkedIn member's profile.

    First call with confirm_publish=False to review the preview.
    Publish only after a separate explicit call with confirm_publish=True.
    """
    if not text.strip():
        return "Post text cannot be empty."

    if not confirm_publish:
        return (
            "Publication not confirmed. Nothing was posted.\n\n"
            f"Post preview:\n{text}\n\n"
            "Review this text. To publish it, call this tool again "
            "with confirm_publish=True."
        )

    try:
        return publish_text_post(text)
    except LinkedInPublishUncertainError:
        return (
            "LinkedIn publishing outcome is uncertain. The post may have been "
            "published. Verify LinkedIn before retrying."
        )
    except Exception as error:
        return f"LinkedIn publishing failed: {error}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
