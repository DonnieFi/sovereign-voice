#include <assert.h>
#include <string.h>
#include <sodium.h>

/* RFC 8032 section 7.1, TEST 1 (empty message). */
int main(void) {
    const char *seed_hex = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60";
    const char *pub_hex = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a";
    const char *sig_hex = "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
                          "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b";
    unsigned char seed[crypto_sign_SEEDBYTES], pub[crypto_sign_PUBLICKEYBYTES];
    unsigned char secret[crypto_sign_SECRETKEYBYTES], sig[crypto_sign_BYTES];
    unsigned long long len = 0;
    const unsigned char msg[] = "";
    char hex[2 * crypto_sign_BYTES + 1];
    assert(sodium_init() >= 0);
    assert(sodium_hex2bin(seed, sizeof(seed), seed_hex, strlen(seed_hex), NULL, NULL, NULL) == 0);
    assert(crypto_sign_seed_keypair(pub, secret, seed) == 0);
    assert(strcmp(sodium_bin2hex(hex, sizeof(hex), pub, sizeof(pub)), pub_hex) == 0);
    assert(crypto_sign_detached(sig, &len, msg, 0, secret) == 0);
    assert(len == sizeof(sig));
    assert(strcmp(sodium_bin2hex(hex, sizeof(hex), sig, sizeof(sig)), sig_hex) == 0);
    assert(crypto_sign_verify_detached(sig, msg, 0, pub) == 0);
    sig[0] ^= 1;
    assert(crypto_sign_verify_detached(sig, msg, 0, pub) != 0);
}
