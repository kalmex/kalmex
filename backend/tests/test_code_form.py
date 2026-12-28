"""The form of a code argument (services/ai/arguments._code): a part may start with a digit and the case is the
model's (S18.387 real run 20 Dec: every remember of a '3D model' fact was refused on its subject), while a code still
holds a letter, has no space and carries no number of three digits or more."""
import pytest

from services.ai.arguments import _code


@pytest.mark.parametrize('text', ['3d_model.delivery_time', 'business.3D_model_delivery_time', 'basic_tune_up.price',
                                  'delivery.3d_models', 'q4', 'a'])
def test_a_code_is_accepted(text):
    assert _code(text) is not None


@pytest.mark.parametrize('text', ['5', '12', 'price.1250', '3D model delivery', 'a' * 65, '', '_x', 'x_', 'x..y'])
def test_not_a_code_is_refused(text):
    assert _code(text) is None
