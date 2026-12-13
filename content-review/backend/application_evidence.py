"""In-process provenance carrier. JSON supplied by clients cannot construct it."""
from copy import deepcopy


class GovernedEvidence(dict):
    def __init__(self,snapshot):
        super().__init__(governed=True)
        self.snapshot=snapshot
        self.raw_content=snapshot['raw_content'] or ''
        self.raw_cover_url=snapshot['raw_cover_url'] or ''
        self.raw_content_type=snapshot['raw_content_type'] or ''

    def for_note(self,note):
        if (str(note.get('content') or '')==self.raw_content
                and str(note.get('cover_url') or '')==self.raw_cover_url
                and str(note.get('content_type') or '')==self.raw_content_type):
            return deepcopy(self.snapshot['materialEvidence'])
        # A preview changes content before it is persisted. Re-derive using the
        # same immutable assets; never promote OCR from a text declaration alone.
        import json
        import pilot_materials as materials
        snapshot=self.snapshot
        raw=json.loads(snapshot['raw_source_json'])
        material=dict(raw['input'])
        material['raw_content']=note.get('content')
        material['raw_cover_url']=note.get('cover_url')
        material['raw_content_type']=note.get('content_type')
        if snapshot['source_kind']=='legacy':
            kind='legacy'
        else:kind='material'
        values,assets=materials._derive(material,kind,raw['actor'],snapshot['imported_at'])
        return materials._capabilities(values,assets)


def hydrate(note):
    from application_db import current_target,actor_required
    from pilot_materials import read_material
    snapshot=read_material(current_target(),actor_required()['subject'],note['id'])
    if snapshot is None:
        # A metrics-only import legitimately has no material version yet.
        if note.get('content') or note.get('cover_url'):
            raise ValueError('Application material is missing provenance')
        return note
    note['material_source_evidence']=GovernedEvidence(snapshot)
    note['materialEvidence']=snapshot['materialEvidence']
    return note
