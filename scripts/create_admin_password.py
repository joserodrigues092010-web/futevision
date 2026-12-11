import getpass

from werkzeug.security import generate_password_hash


password = getpass.getpass("Nova senha administrativa (mínimo 12 caracteres): ")
if len(password) < 12:
    raise SystemExit("A senha deve ter pelo menos 12 caracteres.")
confirmation = getpass.getpass("Confirma a senha: ")
if password != confirmation:
    raise SystemExit("As senhas não coincidem.")
print("\nAdiciona esta linha ao .env:\n")
print("ADMIN_PASSWORD_HASH=" + generate_password_hash(password))
