import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('publication_guard', Path(__file__).with_name('check_public_export.py'))
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class PublicationGuardTests(unittest.TestCase):
    def test_provider_key_is_blocked(self):
        self.assertTrue(guard.text_issues('sk-' + 'a' * 32))

    def test_github_token_is_blocked(self):
        self.assertTrue(guard.text_issues('ghp_' + 'a' * 36))

    def test_private_profile_is_blocked(self):
        value = 'C:' + '\\Users\\' + 'named-developer' + '\\project'
        self.assertTrue(guard.text_issues(value))

    def test_json_escaped_private_profile_is_blocked(self):
        value = 'C:' + '\\\\Users\\\\' + 'named-developer' + '\\\\project'
        self.assertTrue(guard.text_issues(value))

    def test_private_posix_profile_is_blocked(self):
        self.assertTrue(guard.text_issues('/home/' + 'named-developer' + '/project'))

    def test_generic_test_profile_is_allowed(self):
        self.assertFalse(guard.text_issues('C:' + '\\Users\\doctor\\project'))

    def test_public_windows_directory_is_allowed(self):
        self.assertFalse(guard.text_issues('C:' + '\\Users\\Public\\Documents'))

    def test_local_backend_and_public_endpoint_are_allowed(self):
        self.assertFalse(guard.text_issues('http://127.0.0.1:8000 https://api.deepseek.com'))

    def test_non_secret_placeholder_is_allowed(self):
        self.assertFalse(guard.text_issues('API_KEY_NOT_INCLUDED_CONFIGURE_YOUR_OWN'))

    def test_privacy_detection_regex_is_not_a_private_path(self):
        self.assertFalse(guard.text_issues(r'(?i)(?:/Users/|/home/)'))

    def test_markdown_generic_path_is_allowed(self):
        self.assertFalse(guard.text_issues('`C:' + '\\Users\\...`'))

    def test_private_commit_email_is_blocked(self):
        self.assertTrue(guard.commit_issues(b'author developer <developer@example.invalid> 1 +0000\n'))

    def test_account_noreply_commit_is_allowed(self):
        self.assertFalse(guard.commit_issues(b'author HELLOWORLDX-code <362689916+HELLOWORLDX-code@users.noreply.github.com> 1 +0000\n'))

    def test_personal_maintainer_commit_name_is_blocked(self):
        self.assertTrue(guard.commit_issues(b'author local-profile <362689916+HELLOWORLDX-code@users.noreply.github.com> 1 +0000\n'))


if __name__ == '__main__':
    unittest.main()
