from flask_login import UserMixin

class User(UserMixin):
    def __init__(self, id: int, username: str, role: str, is_global_admin: int = 0):
        self.id = int(id)
        self.username = username
        self.role = role
        self._is_global_admin = bool(is_global_admin)

    def get_id(self):
        return str(self.id)

    @property
    def is_global_admin(self) -> bool:
        return self._is_global_admin