import pytest
from backend.core.exceptions import EmptyDatasetError, FileParsingError, UnsupportedFileFormatError
from backend.core.parsers import CSVParser, JSONParser, ParserFactory, XMLParser


def test_csv_parser_and_chunk_generator(tmp_path):
    csv_file = tmp_path / "sample.csv"
    csv_file.write_text("id,name,score\n1,Alice,95\n2,Bob,88\n3,Cara,91\n", encoding="utf-8")

    parser = CSVParser(csv_file)
    df = parser.parse()
    assert len(df) == 3
    assert list(df.columns) == ["id", "name", "score"]

    chunks = list(parser.iter_chunks(chunk_size=2))
    assert len(chunks) == 2
    assert len(chunks[0]) == 2


def test_json_parser_and_malformed_handling(tmp_path):
    valid_json = tmp_path / "valid.json"
    valid_json.write_text('{"data": [{"id": 1, "city": "Austin"}, {"id": 2, "city": "Denver"}]}')
    df = JSONParser(valid_json).parse()
    assert len(df) == 2

    bad_json = tmp_path / "broken.json"
    bad_json.write_text('{"data": [unclosed_json')
    with pytest.raises(FileParsingError):
        JSONParser(bad_json).parse()


def test_xml_parser_and_invalid_xml(tmp_path):
    xml_file = tmp_path / "items.xml"
    xml_file.write_text("<root><row><id>1</id><val>10</val></row><row><id>2</id><val>20</val></row></root>")
    df = XMLParser(xml_file).parse()
    assert len(df) == 2
    assert "id" in df.columns

    bad_xml = tmp_path / "bad.xml"
    bad_xml.write_text("<root><unclosed></root>")
    with pytest.raises(FileParsingError):
        XMLParser(bad_xml).parse()


def test_empty_and_unsupported_files(tmp_path):
    empty_file = tmp_path / "empty.csv"
    empty_file.write_text("")
    with pytest.raises(EmptyDatasetError):
        CSVParser(empty_file).parse()

    unsupported = tmp_path / "notes.txt"
    unsupported.write_text("hello")
    with pytest.raises(UnsupportedFileFormatError):
        ParserFactory.get_parser(unsupported)