import services_catalog


def test_document_services_are_files():
    assert services_catalog.category('EIEDN Paperless', 'http://eiedn-paperless:8000/') == 'files'
    assert services_catalog.category('Portable Document Repo', 'http://NM5PB-E750:80/reference') == 'files'
    assert services_catalog.category('NextCloud', 'http://w0gq-col-apps:80/') == 'files'


def test_mattermost_is_chat():
    assert services_catalog.category('Mattermost [chat]', 'http://w0gq-col-apps:8065/') == 'chat'
