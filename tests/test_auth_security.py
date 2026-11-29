import unittest

from auth_security import hash_password, hash_session_token, new_session_token, verify_password


class AuthSecurityTests(unittest.TestCase):
    def test_password_hash_is_salted_and_verifies(self):
        password = "a-long-example-password"
        first_hash = hash_password(password)
        second_hash = hash_password(password)

        self.assertNotEqual(first_hash, second_hash)
        self.assertTrue(verify_password(password, first_hash))
        self.assertFalse(verify_password("wrong-password", first_hash))

    def test_session_token_is_random_and_only_a_hash_is_stored(self):
        first = new_session_token()
        second = new_session_token()

        self.assertNotEqual(first, second)
        self.assertNotEqual(first, hash_session_token(first))
        self.assertEqual(len(hash_session_token(first)), 64)


if __name__ == "__main__":
    unittest.main()
