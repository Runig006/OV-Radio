import unittest

from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import InvalidRequestError
from sqlmodel import Session, SQLModel

import ov_radio.models  # noqa: F401  every model mapped
from ov_radio.models import Album, Artist


class NoLazyLoadTest(unittest.TestCase):
    def test_every_relationship_raises(self) -> None:
        # A relationship without lazy="raise_on_sql" would load behind the query, which async cannot
        loose: list[str] = []
        for mapper in inspect(Album).registry.mappers:
            for relationship in mapper.relationships:
                if relationship.lazy != "raise_on_sql":
                    loose.append("{}.{} lazy={}".format(mapper.class_.__name__, relationship.key, relationship.lazy))
        self.assertEqual(loose, [])

    def test_not_loaded_says_which(self) -> None:
        engine = create_engine("sqlite://")
        SQLModel.metadata.create_all(engine)
        with Session(engine) as session:
            artist = Artist(name="Morat")
            session.add(artist)
            session.flush()
            session.add(Album(name="Balas Perdidas", artist_id=artist.id))
            session.commit()
        with Session(engine) as session:
            album = session.get(Album, 1)
            with self.assertRaises(InvalidRequestError) as raised:
                album.artist
        self.assertIn("Album.artist", str(raised.exception))
