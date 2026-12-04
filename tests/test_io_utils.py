from src.io_utils import read_csv_robust


def test_read_csv_robust_reads_utf8_sig():
    raw = "姓名,age,bmi\n张三,45,23.5\n".encode("utf-8-sig")

    df = read_csv_robust(raw)

    assert df.loc[0, "姓名"] == "张三"
    assert df.loc[0, "age"] == 45


def test_read_csv_robust_reads_gbk():
    raw = "姓名,age,bmi\n李四,52,26.1\n".encode("gbk")

    df = read_csv_robust(raw)

    assert df.loc[0, "姓名"] == "李四"
    assert df.loc[0, "bmi"] == 26.1
