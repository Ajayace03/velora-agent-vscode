import os

settings = {'limit': int(os.environ.get('PAGE_LIMIT', '20')), 'debug': os.getenv('DEBUG') == '1'}
