import unittest
from unittest.mock import patch

import server
from linkedin_client import LinkedInPublishError, LinkedInPublishUncertainError


class MCPPublishTests(unittest.TestCase):
    def test_preview_does_not_dispatch(self):
        with patch.object(server, "publish_text_post") as publish:
            message = server.publish_linkedin_post("A preview")
        self.assertIn("Publication not confirmed", message)
        publish.assert_not_called()

    def test_uncertain_publish_tells_caller_to_verify_linkedin(self):
        with patch.object(
            server, "publish_text_post", side_effect=LinkedInPublishUncertainError
        ) as publish:
            message = server.publish_linkedin_post("A post", confirm_publish=True)
        self.assertIn("outcome is uncertain", message)
        self.assertIn("Verify LinkedIn before retrying", message)
        self.assertNotIn("failed", message)
        publish.assert_called_once_with("A post")

    def test_known_rejection_is_reported_as_failure(self):
        with patch.object(
            server, "publish_text_post", side_effect=LinkedInPublishError(401)
        ):
            message = server.publish_linkedin_post("A post", confirm_publish=True)
        self.assertIn("failed", message)
        self.assertIn("HTTP 401", message)
