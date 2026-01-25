"""
Test script for detecting if a business is 24/7 based on scraped hours data.
"""

from typing import Dict, Optional


def is_24_7(hours: Optional[Dict[str, str]]) -> bool:
    """
    Determine if a business operates 24/7 based on scraped hours data.

    Args:
        hours: Dictionary mapping day names to time ranges, e.g.:
               {"Monday": "Open 24 hours", "Tuesday": "Open 24 hours", ...}

    Returns:
        True if the business appears to be open 24/7, False otherwise.
    """
    if not hours:
        return False

    # Common indicators of 24-hour operation in Google Maps
    twenty_four_hour_indicators = [
        "open 24 hours",
        "24 hours",
        "24 hrs",
        "24hr",
        "12:00 am – 12:00 am",
        "12:00am – 12:00am",
        "12:00 am - 12:00 am",
        "12:00am - 12:00am",
        "00:00 – 00:00",
        "00:00 - 00:00",
        "midnight – midnight",
        "midnight - midnight",
    ]

    # Required days for a business to be considered 24/7
    required_days = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}

    # Normalize and check hours
    found_days = set()
    all_24_hour = True

    for day, time_range in hours.items():
        day_lower = day.lower().strip()
        time_lower = time_range.lower().strip()

        # Track which days we have data for
        for req_day in required_days:
            if req_day in day_lower:
                found_days.add(req_day)
                break

        # Check if this day is 24 hours
        is_24_hour_day = any(indicator in time_lower for indicator in twenty_four_hour_indicators)

        if not is_24_hour_day:
            all_24_hour = False

    # Business is 24/7 if we have all 7 days and they're all 24 hours
    return len(found_days) == 7 and all_24_hour


# Test cases
if __name__ == "__main__":
    print("Testing is_24_7 function\n" + "=" * 50)

    # Test case 1: Typical 24/7 business (Google Maps format)
    hours_24_7 = {
        "Monday": "Open 24 hours",
        "Tuesday": "Open 24 hours",
        "Wednesday": "Open 24 hours",
        "Thursday": "Open 24 hours",
        "Friday": "Open 24 hours",
        "Saturday": "Open 24 hours",
        "Sunday": "Open 24 hours",
    }
    result = is_24_7(hours_24_7)
    print(f"Test 1 - Typical 24/7 (Open 24 hours): {result}")
    assert result == True, "Should be 24/7"

    # Test case 2: Regular business hours
    hours_regular = {
        "Monday": "9:00 AM – 5:00 PM",
        "Tuesday": "9:00 AM – 5:00 PM",
        "Wednesday": "9:00 AM – 5:00 PM",
        "Thursday": "9:00 AM – 5:00 PM",
        "Friday": "9:00 AM – 5:00 PM",
        "Saturday": "10:00 AM – 2:00 PM",
        "Sunday": "Closed",
    }
    result = is_24_7(hours_regular)
    print(f"Test 2 - Regular business hours: {result}")
    assert result == False, "Should NOT be 24/7"

    # Test case 3: Mixed hours (some days 24hr, some not)
    hours_mixed = {
        "Monday": "Open 24 hours",
        "Tuesday": "Open 24 hours",
        "Wednesday": "Open 24 hours",
        "Thursday": "Open 24 hours",
        "Friday": "Open 24 hours",
        "Saturday": "8:00 AM – 10:00 PM",
        "Sunday": "8:00 AM – 10:00 PM",
    }
    result = is_24_7(hours_mixed)
    print(f"Test 3 - Mixed hours (weekdays 24hr, weekends not): {result}")
    assert result == False, "Should NOT be 24/7"

    # Test case 4: Empty hours
    result = is_24_7(None)
    print(f"Test 4 - None hours: {result}")
    assert result == False, "Should NOT be 24/7"

    result = is_24_7({})
    print(f"Test 5 - Empty dict hours: {result}")
    assert result == False, "Should NOT be 24/7"

    # Test case 6: Alternative 24-hour format (midnight to midnight)
    hours_midnight = {
        "Monday": "12:00 AM – 12:00 AM",
        "Tuesday": "12:00 AM – 12:00 AM",
        "Wednesday": "12:00 AM – 12:00 AM",
        "Thursday": "12:00 AM – 12:00 AM",
        "Friday": "12:00 AM – 12:00 AM",
        "Saturday": "12:00 AM – 12:00 AM",
        "Sunday": "12:00 AM – 12:00 AM",
    }
    result = is_24_7(hours_midnight)
    print(f"Test 6 - Midnight to midnight format: {result}")
    assert result == True, "Should be 24/7"

    # Test case 7: Missing days (only 5 days provided)
    hours_missing_days = {
        "Monday": "Open 24 hours",
        "Tuesday": "Open 24 hours",
        "Wednesday": "Open 24 hours",
        "Thursday": "Open 24 hours",
        "Friday": "Open 24 hours",
    }
    result = is_24_7(hours_missing_days)
    print(f"Test 7 - Missing weekend days: {result}")
    assert result == False, "Should NOT be 24/7 (missing Sat/Sun)"

    # Test case 8: 24 hours with different casing
    hours_case = {
        "monday": "OPEN 24 HOURS",
        "TUESDAY": "open 24 hours",
        "Wednesday": "Open 24 Hours",
        "Thursday": "Open 24 hours",
        "Friday": "Open 24 hours",
        "Saturday": "Open 24 hours",
        "Sunday": "Open 24 hours",
    }
    result = is_24_7(hours_case)
    print(f"Test 8 - Various casing: {result}")
    assert result == True, "Should be 24/7 (case insensitive)"

    print("\n" + "=" * 50)
    print("All tests passed!")
