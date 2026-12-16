from datetime import date, timedelta
import pytest
from Backend.application.options.master_acquisition import normalize_candidate

HEADER = "EXCH_ID,SEGMENT,SECURITY_ID,INSTRUMENT,UNDERLYING_SYMBOL,SM_EXPIRY_DATE,STRIKE_PRICE,OPTION_TYPE,LOT_SIZE\n"

def candidate():
    expiry = (date.today() + timedelta(days=7)).isoformat()
    return HEADER + f"NSE,D,12345,OPTIDX,NIFTY,{expiry},23000,CE,65\nNSE,D,12346,OPTIDX,NIFTY,{expiry},23000,PE,65\n"

def test_candidate_never_approved():
    result = normalize_candidate(candidate().encode())
    assert result["approved"] is False
    assert len(result["rows"]) == 2
    assert result["rows"][0]["lot_size"] == 65

@pytest.mark.parametrize("change", [lambda s: s.replace("LOT_SIZE", "UNKNOWN"),
    lambda s: s.replace("12346", "12345"), lambda s: s.replace(",65", ",65.5"),
    lambda s: s.replace(",PE,", ",CE,"), lambda s: s.replace("23000", "NaN")])
def test_invalid_candidate(change):
    with pytest.raises(ValueError):
        normalize_candidate(change(candidate()).encode())
