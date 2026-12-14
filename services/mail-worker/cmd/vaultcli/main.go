package main

import (
	"flag"
	"fmt"
	"os"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
)

func main() {
	mode := flag.String("mode", "", "encrypt or decrypt")
	workspace := flag.String("workspace", "", "workspace UUID for AAD")
	data := flag.String("data", "", "plaintext (encrypt) or v1:... ciphertext (decrypt)")
	flag.Parse()

	masterKey := os.Getenv("ENCRYPTION_MASTER_KEY")
	if masterKey == "" {
		fmt.Fprintln(os.Stderr, "ENCRYPTION_MASTER_KEY environment variable is required")
		os.Exit(1)
	}

	vault, err := crypto.NewVaultFromHex(masterKey)
	if err != nil {
		fmt.Fprintf(os.Stderr, "vault init error: %v\n", err)
		os.Exit(1)
	}

	switch *mode {
	case "encrypt":
		out, err := vault.EncryptString(*workspace, *data)
		if err != nil {
			fmt.Fprintf(os.Stderr, "encrypt error: %v\n", err)
			os.Exit(1)
		}
		fmt.Print(out)
	case "decrypt":
		out, err := vault.DecryptString(*workspace, *data)
		if err != nil {
			fmt.Fprintf(os.Stderr, "decrypt error: %v\n", err)
			os.Exit(1)
		}
		fmt.Print(out)
	default:
		fmt.Fprintf(os.Stderr, "invalid -mode %q: expected encrypt or decrypt\n", *mode)
		os.Exit(2)
	}
}
