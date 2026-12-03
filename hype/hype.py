import hashlib
import json
import logging
import os.path
import time

import schedule
from mastodon import Mastodon

from .config import Config

# Mastodon's default limit for the profile bio
DEFAULT_MAX_NOTE_LENGTH = 500
# Remembers which avatar and header were uploaded last
IMAGE_STATE_PATH = "secrets/profile_images.json"


class Hype:
    def __init__(self, config: Config) -> None:
        self.config = config
        logging.basicConfig(
            format="%(asctime)s %(levelname)-8s %(message)s",
            level=logging.getLevelName(self.config.log_level),
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        self.log = logging.getLogger("hype")
        self.log.info("Config loaded")

    def login(self):
        self.log.info(f"Logging in to {self.config.bot_account.server}")
        self.client = Mastodon(
            api_base_url=self.config.bot_account.server,
            access_token=self.config.bot_account.access_token
          )

    def update_profile(self):
        self.log.info("Update bot profile")
        note = self.build_profile_note(
            self.config.profile_prefix,
            [str(instance) for instance in self.config.subscribed_instances],
            self.max_note_length(),
        )
        fields = [(key, value) for key, value in self.config.fields.items()]
        # A failed profile update must not stop the bot from boosting
        try:
            account = self.client.account_update_credentials(
                note=note, bot=True, discoverable=True, fields=fields
            )
        except Exception as e:
            self.log.error(f"Could not update bot profile - {e}")
        else:
            if note and not account.get("note"):
                self.log.warning(
                    "Profile was updated but the server returned an empty bio"
                )
            else:
                self.log.info(
                    f"Bot profile updated ({len(note)} characters in bio)"
                )
        self.update_profile_images()

    def update_profile_images(self):
        """Upload the configured avatar and header if the profile differs.

        The server re-encodes uploaded images, so they cannot be compared
        with the local files directly. Instead the checksum of every
        uploaded file is remembered together with the image URL the server
        returned for it. An image is uploaded again when the local file
        changed or when the profile shows a different image.
        """
        images = {"avatar": self.config.avatar, "header": self.config.header}
        if not any(images.values()):
            return
        try:
            state = self.load_image_state()
            account = self.client.account_verify_credentials()
            for kind, path in images.items():
                if not path:
                    continue
                if not os.path.isfile(path):
                    self.log.warning(f"Profile {kind}: file {path} not found")
                    continue
                with open(path, "rb") as image_file:
                    checksum = hashlib.sha256(image_file.read()).hexdigest()
                known = state.get(kind) or {}
                if (
                    known.get("sha256") == checksum
                    and known.get("url") == account.get(kind)
                ):
                    self.log.info(f"Profile {kind} is up to date")
                    continue
                self.log.info(f"Profile {kind} does not match {path}, uploading")
                account = self.client.account_update_credentials(**{kind: path})
                state[kind] = {"sha256": checksum, "url": account.get(kind)}
                self.save_image_state(state)
        except Exception as e:
            self.log.error(f"Could not update profile images - {e}")

    def load_image_state(self) -> dict:
        try:
            with open(IMAGE_STATE_PATH, "r") as state_file:
                state = json.load(state_file)
                return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_image_state(self, state: dict):
        try:
            os.makedirs(os.path.dirname(IMAGE_STATE_PATH), exist_ok=True)
            with open(IMAGE_STATE_PATH, "w") as state_file:
                json.dump(state, state_file)
        except OSError as e:
            # Without the state file the image is simply uploaded again next start
            self.log.warning(f"Could not remember uploaded profile images - {e}")

    def max_note_length(self) -> int:
        # Servers reject a bio that is longer than their configured limit
        try:
            return int(
                self.client.instance_v2()["configuration"]["accounts"][
                    "max_note_length"
                ]
            )
        except Exception:
            return DEFAULT_MAX_NOTE_LENGTH

    @staticmethod
    def build_profile_note(prefix: str, instances: list, max_length: int) -> str:
        lines = [prefix.strip()] if prefix and prefix.strip() else []
        for index, instance in enumerate(instances):
            remaining = len(instances) - index - 1
            suffix = f"… and {remaining} more" if remaining else ""
            candidate = lines + [f"- {instance}"] + ([suffix] if suffix else [])
            if len("\n".join(candidate)) > max_length:
                # Does not fit: say how many instances were left out instead
                lines.append(f"… and {remaining + 1} more")
                break
            lines.append(f"- {instance}")
        return "\n".join(lines)[:max_length]

    def boost(self):
        self.log.info("Run boost")
        self.boost_trending()
        self.boost_accounts()

    def boost_trending(self):
        for instance in self.config.subscribed_instances:
            try:
                # Create mastodon API client
                mastodon_client = self.init_client(instance.name)
                # Fetch statuses from every subscribed instance
                trending_statuses = mastodon_client.trending_statuses()[
                    : instance.limit
                ]
                if not trending_statuses:
                    self.log.info(f"{instance.name}: no trending posts")
                self.boost_statuses(instance.name, trending_statuses)
            except Exception as e:
                self.log.error(
                    f"{instance.name}: Could not fetch instance. Sorry. - {e}"
                )

    def boost_accounts(self):
        for account in self.config.subscribed_accounts:
            try:
                # Ask the account's home instance, it has the complete timeline
                mastodon_client = self.init_client(account.instance)
                remote_account = mastodon_client.account_lookup(account.username)
                statuses = mastodon_client.account_statuses(
                    remote_account["id"],
                    exclude_replies=True,
                    exclude_reblogs=True,
                    limit=account.limit,
                )
                # Only boost what the author posted publicly
                statuses = [
                    status for status in statuses if status["visibility"] == "public"
                ]
                if not statuses:
                    self.log.info(f"{account.handle}: no recent public posts")
                # Oldest first, so boosts appear in the order they were posted
                self.boost_statuses(account.handle, list(reversed(statuses)))
            except Exception as e:
                self.log.error(
                    f"{account.handle}: Could not fetch account. Sorry. - {e}"
                )

    def boost_statuses(self, source: str, remote_statuses: list):
        counter = 0
        for remote_status in remote_statuses:
            counter += 1
            progress = f"{source}: {counter}/{len(remote_statuses)}"
            # Get snowflake-id of status on the instance where the status will be boosted  # noqa: E501
            status = self.client.search_v2(
                remote_status["uri"], result_type="statuses"
            )["statuses"]
            if len(status) > 0:
                status = status[0]
                # check if post comes from a filtered instance
                source_account = status["account"]["acct"].split("@")
                server = source_account[-1]
                filtered = server in self.config.filtered_instances
                already_boosted = status["reblogged"]
                missing_alt_text = (
                    self.config.ignore_no_alt_txt
                    and self.has_media_without_alt_text(status)
                )
                # Boost if not already boosted
                if already_boosted:
                    action = "ignore (already boosted)"
                elif filtered:
                    action = "ignore (filtered instance)"
                elif missing_alt_text:
                    action = "ignore (media without alt text)"
                else:
                    self.client.status_reblog(status)
                    action = "boost"
                self.log.info(f"{progress} {action}")
            else:
                self.log.warning(f"{progress} could not find post by id")

    @staticmethod
    def has_media_without_alt_text(status) -> bool:
        for media in status.get("media_attachments") or []:
            description = media.get("description")
            if not description or not description.strip():
                return True
        return False

    def start(self):
        self.boost()
        self.log.info(f"Schedule run every {self.config.interval} minutes")
        schedule.every(self.config.interval).minutes.do(self.boost)
        while True:
            schedule.run_pending()
            time.sleep(1)

    def init_client(self, instance_name: str) -> Mastodon:
        secret_path = f"secrets/{instance_name}_clientcred.secret"
        if not os.path.isfile(secret_path):
            self.log.info(f"Initialize client for {instance_name}")
            Mastodon.create_app(
                instance_name,
                api_base_url=f"https://{instance_name}",
                to_file=secret_path,
            )
        else:
            self.log.info(f"Client for {instance_name} is already initialized.")
        return Mastodon(
            client_id=secret_path,
            ratelimit_method="pace",
        )
