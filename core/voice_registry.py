"""Named PentaToon Hindi profiles and explicit owner-approved voice sharing.

The voices table keeps the existing asset slugs. voice_profiles also holds safe
public aliases and reusable voices that do not yet have a character asset.
"""
from __future__ import annotations
import re


def resolve_voice(registry, key):
    """Resolve an exact asset slug or named profile, without an auto fallback."""
    return registry['voices'].get(key, registry.get('voice_profiles', {}).get(key, {}))


def approved_hindi_profile(row):
    return (isinstance(row, dict) and row.get('voice_lock') == 'manual'
            and row.get('approved_for_hindi') is True and row.get('language') == 'hi'
            and isinstance(row.get('voice_id'), str)
            and re.fullmatch(r'[A-Za-z0-9]{20}', row['voice_id']) is not None)


def shared_voice_allowed(registry, keys, voice_id):
    """Sharing is allowed only for explicitly linked, manually locked profiles."""
    profiles = registry.get('voice_profiles', {})
    for key in keys:
        row = resolve_voice(registry, key)
        name = row.get('voice_profile')
        profile = profiles.get(name, {})
        if not (approved_hindi_profile(row) and approved_hindi_profile(profile)
                and row['voice_id'] == profile['voice_id'] == voice_id
                and (key == name or profile.get('character_key') == key)):
            return False
    return bool(keys)
