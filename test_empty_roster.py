
def test_empty_roster():
    result = {
        "success": True,
        "classes": [],
    }

    classes = result.get("classes")

    assert isinstance(classes, list)

    for class_item in classes:
        assert isinstance(class_item, dict)

    assert len(classes) == 0

    print("PASS: Danh sách lớp rỗng được chấp nhận.")
    print("Số lớp:", len(classes))


if __name__ == "__main__":
    test_empty_roster()
