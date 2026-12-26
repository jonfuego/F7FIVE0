"""SQLAlchemy models.

Importing this package registers every model on `Base.metadata`, which is
what Alembic autogenerate reads. Keep all model modules imported here.
"""
from app.db import Base

# Identity
from app.models.user import User, Session as UserSession, AuthEvent  # noqa: F401
from app.models.login_attempt import LoginAttempt  # noqa: F401
from app.models.webauthn import WebAuthnCredential, WebAuthnChallenge  # noqa: F401

# Libraries + canonical metadata
from app.models.library import (  # noqa: F401
    Library, LibraryFolder, UserLibraryAccess,
)
from app.models.movie import Movie  # noqa: F401
from app.models.tv import Series, Season, Episode  # noqa: F401
from app.models.music import (  # noqa: F401
    Artist, Album, ArtistAlias, ArtistMerge, MusicVideo, MusicVideoRelease,
    Track,
)

# Physical files + playback + transcoding + sharing
from app.models.media_file import MediaFile  # noqa: F401
from app.models.playback import PlaybackQueue, WatchProgress, WatchHistory  # noqa: F401
from app.models.track_play import TrackPlay  # noqa: F401
from app.models.transcode import TranscodeSession, TranscodeCache  # noqa: F401
from app.models.share import ShareLink  # noqa: F401

# Admin overrides
from app.models.art import ArtOverride  # noqa: F401

# Metadata editor locks
from app.models.metadata_lock import MetadataLock  # noqa: F401

# Media requests
from app.models.request import Request  # noqa: F401

# In-app notifications (request flow)
from app.models.notification import Notification  # noqa: F401

# Intro / credits markers
from app.models.markers import MediaMarker  # noqa: F401

# Phase 2 smart-audio analysis
from app.models.audio_analysis import (  # noqa: F401
    TrackAudioAnalysis, TrackSimilarity,
)

# Podcasts: shows, episodes, per-user subscriptions and progress
from app.models.podcast import (  # noqa: F401
    Podcast, PodcastEpisode, PodcastEpisodeProgress, PodcastSubscription,
)

# Small Admin-page settings (TMDB key, reminder state)
from app.models.app_setting import AppSetting  # noqa: F401

# Saved library views, per user
from app.models.view_pref import UserViewPref  # noqa: F401

# Collections (TMDB-auto and admin-manual groups of media)
from app.models.collection import Collection, CollectionItem  # noqa: F401

# Organizer journals (rename/retag run history)
from app.models.organizer import OrganizerJournal, OrganizerJournalItem  # noqa: F401

# Watch Together rooms and members
from app.models.room import RoomMember, RoomMessage, RoomQueueItem, WatchRoom  # noqa: F401

__all__ = ["Base"]
