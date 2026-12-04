"""Linux locale selection and adapted ACC-Windows catalogs."""
import json
import os
from pathlib import Path
import re

LANGUAGES=('auto','en','it','es','de','fr')


def resolve_language(value='auto', environ=None):
    if value not in LANGUAGES:
        raise ValueError('Unsupported language: '+value)
    if value != 'auto':
        return value
    env = os.environ if environ is None else environ
    names = env.get('LC_ALL') or env.get('LANGUAGE') or env.get('LC_MESSAGES') or env.get('LANG') or 'en'
    for name in names.split(':'):
        code=re.split('[-_.@]', name.lower())[0]
        if code in LANGUAGES[1:]:
            return code
    return 'en'


class Translator:
    def __init__(self, language='auto'):
        self.language=resolve_language(language)
        data=json.loads(Path(__file__).with_name('locales.json').read_text(encoding='utf-8'))
        self.catalog=data[self.language]

    def __call__(self, key, *values):
        return self.catalog.get(key, key).format(*values)

    def status(self, status):
        return self({'WAITING':'Waiting','SUCCESS':'Converted','SKIP':'Skipped','FAIL':'Failed',
                     'CANCELLED':'Cancelled'}.get(status, status))

    def message(self, event):
        codes={'CONVERTED':'ConvertedPages','ALREADY_VERIFIED':'VerifiedPages',
               'PUBLISHED_DURABILITY_WARNING':'PersistenceWarning',
               'LOG_WRITE_FAILED':'WorkerFailed','SUCCESS':'ConvertedPages','SKIP':'VerifiedPages','CANCELLED':'CancelledMessage','TIMEOUT':'TimeoutMessage',
               'LOG_COLLISION':'LogCollision','SOURCE_MISSING':'SourceMissing','SOURCE_UNSAFE':'SourceUnsafe',
               'PERSISTENCE_WARNING':'PersistenceWarning','WORKER_FAILED':'WorkerFailed'}
        code=event.get('Code')
        key=codes.get(code,code)
        if key and key in self.catalog:
            params=event.get('Params',{})
            if key in ('ConvertedPages','VerifiedPages'):
                return self(key,event.get('Pages',0))
            try:
                return self.catalog[key].format(**params) if isinstance(params,dict) else self(key,*params)
            except (KeyError,IndexError,ValueError):
                pass
        status, message=event.get('Status'), str(event.get('Message',''))
        if status=='SUCCESS':
            return self('ConvertedPages', event.get('Pages',0))
        if status=='SKIP':
            return self('VerifiedPages', event.get('Pages',0))
        if status=='CANCELLED':
            return self('CancelledMessage')
        if message.startswith('Timeout') or 'Conversion exceeded' in message:
            return self('TimeoutMessage')
        mappings={'Existing PDF is invalid':'ForeignPdf', 'Invalid image ':'InvalidImage',
                  'No supported images':'NoImages', 'Unsafe archive':'UnsafeArchive',
                  'Archive links':'UnsafeArchive', 'Source archive changed':'SourceChanged',
                  'Generated PDF':'InvalidPdf', 'Password-protected':'Password',
                  'Insufficient free disk':'DiskSpace'}
        for prefix,key in mappings.items():
            if message.startswith(prefix):
                return self(key, message[len(prefix):]) if key=='InvalidImage' else self(key)
        if 'limit' in message.lower() or 'Archive exceeds' in message:
            return self('Limits')
        if message.startswith('Log conflicts'):
            return self('LogCollision')
        if message.startswith('Input disappeared') or message.startswith('Input does not exist'):
            return self('SourceMissing')
        if message.startswith('Missing source') or message.startswith('Source missing'):
            return self('SourceMissing')
        if message.startswith('Unsafe source') or message.startswith('Source is a symlink'):
            return self('SourceUnsafe')
        if message=='Conversion cancelled':
            return self('CancelledMessage')
        if message.startswith('No CBZ or CBR'):
            return self('NoFiles')
        if message.startswith('Conflicting PDF destination: '):
            return self('ConflictMessage',message.split(': ',1)[1])
        if message.startswith('Missing dependencies: '):
            return self('DependenciesMissing',message.split(': ',1)[1])
        return message
