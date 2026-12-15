"""Infrastructure owned by someone else isn't read over SSH unless asked for."""

import config
import database
import ssh_collect


def test_external_infrastructure_not_an_ssh_target(mesh, monkeypatch):
    monkeypatch.setattr(config, 'SSH_NODES', '')
    for n in ('k1aa-ours', 'k1bb-theirs'):
        mesh.node(n)
        database.set_node_infrastructure(n, True, 'EOC')
    database.set_node_tag('k1bb-theirs', 'external', True)
    assert ssh_collect.targets() == ['k1aa-ours']
    assert 'k1bb-theirs' in database.get_infrastructure_nodes()
    database.set_node_tag('k1bb-theirs', 'ssh', True)
    assert ssh_collect.targets() == ['k1aa-ours', 'k1bb-theirs']
