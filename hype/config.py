import logging
import os.path
from typing import List, Optional

import yaml


class BotAccount:
    server: str
    access_token: str

    def __init__(self, server: str, access_token: str) -> None:
        self.server = server
        self.access_token = access_token

    def __repr__(self) -> str:
        return f"server: {self.server}, access_token: <redacted>"


class Instance:
    name: str
    limit: int

    def __init__(self, name: str, limit: int) -> None:
        self.name = name
        self.limit = limit if limit > 0 and limit <= 20 else 20

    def __repr__(self) -> str:
        return f"{self.name} (top {self.limit})"


class Account:
    username: str
    instance: str
    limit: int

    def __init__(self, handle: str, limit: int = 5) -> None:
        # Accepts "user@example.social" as well as "@user@example.social"
        username, _, instance = str(handle).strip().lstrip("@").partition("@")
        if not username or not instance:
            raise ConfigException(
                f"Subscribed account '{handle}' must look like user@example.social"
            )
        self.username = username
        self.instance = instance.lower()
        self.limit = limit if isinstance(limit, int) and 0 < limit <= 20 else 5

    @property
    def handle(self) -> str:
        return f"{self.username}@{self.instance}"

    def __repr__(self) -> str:
        return f"@{self.handle} (latest {self.limit})"


class Config:
    bot_account: BotAccount
    interval: int = 60  # minutes
    log_level: str = "INFO"
    subscribed_instances: List = []
    subscribed_accounts: List = []
    filtered_instances: List = []
    profile_prefix: str = ""
    fields: dict = {}
    # Paths of the profile images, None leaves the profile untouched
    avatar: Optional[str] = None
    header: Optional[str] = None
    # Skip posts that have media (image, video, audio) without alt text
    ignore_no_alt_txt: bool = True

    def __init__(self):
        # auth file containing login info
        auth = "/app/config/auth.yaml"
        # settings file containing subscriptions
        conf = "/app/config/config.yaml"
        config_dir = os.path.dirname(conf)

        # only load auth info
        with open(auth, "r") as configfile:
            config = yaml.safe_load(configfile)
            logging.getLogger("Config").debug("Loading auth info")
            if (
                config
                and config.get("bot_account")
                and config["bot_account"].get("server")
                and config["bot_account"].get("access_token")
            ):
                self.bot_account = BotAccount(
                    server=config["bot_account"]["server"],
                    access_token=config["bot_account"]["access_token"],
                )
            else:
                raise ConfigException("Bot account config is incomplete or missing.")

        with open(conf, "r") as configfile:
            config = yaml.safe_load(configfile)
            logging.getLogger("Config").debug("Loading settings")
            if config:
                self.interval = (
                    config["interval"] if config.get("interval") else self.interval
                )
                self.log_level = (
                    config["log_level"] if config.get("log_level") else self.log_level
                )

                self.profile_prefix = (
                    config["profile_prefix"]
                    if config.get("profile_prefix")
                    else self.profile_prefix
                )

                # Explicit None check so that `false` is not mistaken for "unset"
                for key in ("ignore_no_alt_txt", "IGNORE_NO_ALT_TXT"):
                    if config.get(key) is not None:
                        self.ignore_no_alt_txt = bool(config[key])

                self.fields = (
                    {name: value for name, value in config["fields"].items()}
                    if config.get("fields")
                    else {}
                )

                self.subscribed_instances = (
                    [
                        Instance(name, props["limit"])
                        for name, props in config["subscribed_instances"].items()
                    ]
                    if config.get("subscribed_instances")
                    else []
                )

                # Image paths are relative to the config directory
                for key in ("avatar", "header"):
                    if config.get(key):
                        setattr(
                            self, key, os.path.join(config_dir, str(config[key]))
                        )

                # Either a list of handles or a mapping of handle -> {limit: n}
                accounts = config.get("subscribed_accounts") or []
                if isinstance(accounts, dict):
                    self.subscribed_accounts = [
                        Account(handle, (props or {}).get("limit", 5))
                        for handle, props in accounts.items()
                    ]
                else:
                    self.subscribed_accounts = [
                        Account(handle) for handle in accounts
                    ]

                self.filtered_instances = (
                    [
                        name for name in config["filtered_instances"]
                    ]
                    if config.get("filtered_instances")
                    else []
                )


class ConfigException(Exception):
    pass
