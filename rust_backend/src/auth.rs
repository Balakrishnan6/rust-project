use base64::{Engine, engine::general_purpose::URL_SAFE};
use pbkdf2::pbkdf2_hmac;
use rand::{RngCore, rngs::OsRng};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

const PASSWORD_ITERATIONS: u32 = 310_000;

pub fn hash_password(password: &str) -> String {
    let mut salt = [0_u8; 16];
    OsRng.fill_bytes(&mut salt);
    let mut digest = [0_u8; 32];
    pbkdf2_hmac::<Sha256>(password.as_bytes(), &salt, PASSWORD_ITERATIONS, &mut digest);
    format!(
        "pbkdf2_sha256${}${}${}",
        PASSWORD_ITERATIONS,
        URL_SAFE.encode(salt),
        URL_SAFE.encode(digest)
    )
}

pub fn verify_password(password: &str, encoded: &str) -> bool {
    let parts = encoded.split('$').collect::<Vec<_>>();
    if parts.len() != 4 || parts[0] != "pbkdf2_sha256" {
        return false;
    }
    let Ok(iterations) = parts[1].parse::<u32>() else {
        return false;
    };
    if !(100_000..=2_000_000).contains(&iterations) {
        return false;
    }
    let (Ok(salt), Ok(expected)) = (URL_SAFE.decode(parts[2]), URL_SAFE.decode(parts[3])) else {
        return false;
    };
    if expected.len() != 32 {
        return false;
    }
    let mut actual = [0_u8; 32];
    pbkdf2_hmac::<Sha256>(password.as_bytes(), &salt, iterations, &mut actual);
    bool::from(actual.ct_eq(expected.as_slice()))
}

pub fn new_session_token() -> String {
    let mut bytes = [0_u8; 32];
    OsRng.fill_bytes(&mut bytes);
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(bytes)
}

pub fn hash_token(token: &str) -> String {
    format!("{:x}", Sha256::digest(token.as_bytes()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn password_hashes_interoperate_with_python_format() {
        let encoded = hash_password("correct horse battery staple");
        assert!(verify_password("correct horse battery staple", &encoded));
        assert!(!verify_password("wrong password", &encoded));
        assert!(verify_password(
            "Migration test password!",
            "pbkdf2_sha256$310000$MDEyMzQ1Njc4OWFiY2RlZg==$l3thaIv2GvCtbauDPbzm2rO8m0NDV1CGxTZKrfUrnLw="
        ));
    }

    #[test]
    fn session_token_hash_is_stable_and_opaque() {
        let token = new_session_token();
        assert_eq!(token.len(), 43);
        assert_eq!(hash_token(&token).len(), 64);
        assert_eq!(hash_token(&token), hash_token(&token));
    }
}
