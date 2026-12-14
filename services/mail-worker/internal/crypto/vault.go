package crypto

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"

	"github.com/google/uuid"
)

const (
	wirePrefix = "v1:"
	nonceSize  = 12
	tagSize    = 16
)

var (
	ErrInvalidMasterKey = errors.New("master key must be 64 hex characters (32 bytes)")
	ErrInvalidWireData  = errors.New("invalid vault wire format")
	ErrEmptyWorkspaceID = errors.New("workspace_id must not be empty")
	ErrDecryptFailed    = errors.New("vault decryption or authentication failed")
)

// MailboxCredentials mirrors the JSON payload stored in mailboxes.encrypted_credentials.
type MailboxCredentials struct {
	Username          string `json:"username"`
	Password          string `json:"password"`
	AccessToken       string `json:"access_token"`
	RefreshToken      string `json:"refresh_token"`
	TokenExpiry       string `json:"token_expiry"`
	OAuthClientID     string `json:"oauth_client_id"`
	OAuthClientSecret string `json:"oauth_client_secret"`
}

// Vault provides AES-256-GCM encryption and decryption compatible with the Python api-core Vault.
// Wire format: v1:<base64(nonce_12 || ciphertext || tag_16)> with AAD = canonical lowercase workspace_id UTF-8 bytes.
type Vault struct {
	key []byte
}

// NewVaultFromHex initializes a Vault from a 64-character hex-encoded 256-bit key.
func NewVaultFromHex(hexKey string) (*Vault, error) {
	trimmed := strings.TrimSpace(hexKey)
	if len(trimmed) != 64 {
		return nil, ErrInvalidMasterKey
	}
	key, err := hex.DecodeString(trimmed)
	if err != nil || len(key) != 32 {
		return nil, ErrInvalidMasterKey
	}
	return &Vault{key: key}, nil
}

// NewVaultFromBytes initializes a Vault from raw 32-byte key material.
func NewVaultFromBytes(key []byte) (*Vault, error) {
	if len(key) != 32 {
		return nil, ErrInvalidMasterKey
	}
	copied := make([]byte, 32)
	copy(copied, key)
	return &Vault{key: copied}, nil
}

// Encrypt encrypts plaintext bytes under workspaceID AAD and returns v1:<base64(...)>.
func (v *Vault) Encrypt(workspaceID string, plaintext []byte) (string, error) {
	nonce := make([]byte, nonceSize)
	if _, err := io.ReadFull(rand.Reader, nonce); err != nil {
		return "", fmt.Errorf("generate nonce: %w", err)
	}
	return v.encryptWithNonce(workspaceID, nonce, plaintext)
}

// EncryptString encrypts a UTF-8 string under workspaceID AAD.
func (v *Vault) EncryptString(workspaceID, plaintext string) (string, error) {
	return v.Encrypt(workspaceID, []byte(plaintext))
}

func (v *Vault) encryptWithNonce(workspaceID string, nonce, plaintext []byte) (string, error) {
	if len(nonce) != nonceSize {
		return "", fmt.Errorf("invalid nonce length: %d", len(nonce))
	}
	aad, err := canonicalAAD(workspaceID)
	if err != nil {
		return "", err
	}
	block, err := aes.NewCipher(v.key)
	if err != nil {
		return "", fmt.Errorf("aes cipher: %w", err)
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return "", fmt.Errorf("aes gcm: %w", err)
	}

	sealed := gcm.Seal(nil, nonce, plaintext, aad)
	raw := make([]byte, 0, nonceSize+len(sealed))
	raw = append(raw, nonce...)
	raw = append(raw, sealed...)
	return wirePrefix + base64.StdEncoding.EncodeToString(raw), nil
}

// Decrypt decrypts a v1:<base64(...)> token using workspaceID as AAD.
func (v *Vault) Decrypt(workspaceID, token string) ([]byte, error) {
	aad, err := canonicalAAD(workspaceID)
	if err != nil {
		return nil, err
	}
	if !strings.HasPrefix(token, wirePrefix) {
		return nil, ErrInvalidWireData
	}
	encoded := strings.TrimPrefix(token, wirePrefix)
	raw, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidWireData, err)
	}
	if len(raw) < nonceSize+tagSize {
		return nil, fmt.Errorf("%w: payload shorter than %d bytes", ErrInvalidWireData, nonceSize+tagSize)
	}

	nonce := raw[:nonceSize]
	sealed := raw[nonceSize:]

	block, err := aes.NewCipher(v.key)
	if err != nil {
		return nil, fmt.Errorf("aes cipher: %w", err)
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return nil, fmt.Errorf("aes gcm: %w", err)
	}

	plaintext, err := gcm.Open(nil, nonce, sealed, aad)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrDecryptFailed, err)
	}
	return plaintext, nil
}

// DecryptString decrypts a v1:<base64(...)> token into a UTF-8 string.
func (v *Vault) DecryptString(workspaceID, token string) (string, error) {
	pt, err := v.Decrypt(workspaceID, token)
	if err != nil {
		return "", err
	}
	return string(pt), nil
}

// EncryptCredentials marshals and encrypts MailboxCredentials for mailboxes.encrypted_credentials.
func (v *Vault) EncryptCredentials(workspaceID string, creds MailboxCredentials) (string, error) {
	payload, err := json.Marshal(creds)
	if err != nil {
		return "", fmt.Errorf("marshal credentials: %w", err)
	}
	return v.Encrypt(workspaceID, payload)
}

// DecryptCredentials decrypts and unmarshals mailboxes.encrypted_credentials.
func (v *Vault) DecryptCredentials(workspaceID, token string) (MailboxCredentials, error) {
	var creds MailboxCredentials
	pt, err := v.Decrypt(workspaceID, token)
	if err != nil {
		return creds, err
	}
	if err := json.Unmarshal(pt, &creds); err != nil {
		return creds, fmt.Errorf("unmarshal credentials: %w", err)
	}
	return creds, nil
}

func canonicalAAD(workspaceID string) ([]byte, error) {
	trimmed := strings.TrimSpace(workspaceID)
	if trimmed == "" {
		return nil, ErrEmptyWorkspaceID
	}
	if parsed, err := uuid.Parse(trimmed); err == nil {
		return []byte(parsed.String()), nil
	}
	return []byte(strings.ToLower(trimmed)), nil
}
