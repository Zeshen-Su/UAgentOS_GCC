"""Software-only checks; no phone, printer or home service is contacted."""
from modules.hardware.adapters.android_mihome import AndroidMiHomeAdapter
from modules.hardware.adapters.home_assistant import HomeAssistantAdapter
from modules.hardware.adapters.phone_bridge import PhoneBridgeRegistry


def test_phone_registry_roundtrip(tmp_path):
    registry = PhoneBridgeRegistry(tmp_path)
    record = registry.register('Test phone', '127.0.0.1')
    assert registry.all()[record['id']] == record
    assert PhoneBridgeRegistry(tmp_path).all() == registry.all()


def test_home_assistant_requires_configuration():
    adapter = HomeAssistantAdapter()
    adapter.base_url = ''
    adapter.token = ''
    assert adapter.states()['ok'] is False


def test_android_ui_bounds_and_malformed_xml():
    xml = '<hierarchy><node text="Print" bounds="[1,2][3,4]" /></hierarchy>'
    assert AndroidMiHomeAdapter._find_label_bounds(xml, 'Print') == (1, 2, 3, 4)
    assert AndroidMiHomeAdapter._find_label_bounds(xml, 'Missing') is None
    assert AndroidMiHomeAdapter._find_label_bounds('<broken', 'Print') is None
