# -----------------------------------------------------------------------------
# -------------------------------- Disk Jockey --------------------------------
# -----------------------------------------------------------------------------
# Data storage manager.
# Data is organised into data groups, where each data group contains a set of
# datafiles. Every datafile can have a corresponding metadata file.

from pathlib import Path
import csv
import json
import numpy as np
import pickle
import functools
import io

from .Correspondent import Correspondent

from . import Secretary


# JSON serialization of complex ndarrays
# Solution by hpaulj https://stackoverflow.com/a/24375113/901925


class Disk_Jockey():

    object_type_write_mode = {
            "txt" : "w",  # plaintext file
            "csv" : "w",  # csv file. Supports headers and automatic col typing
            "json" : "w", # json file
            "pkl" : "wb", # binary data. Versatile, but not human-readable
            "nda" : "w"   # numpy array. The actual file extension is .csv
        }
    object_type_read_mode = {
            "txt" : "r",
            "csv" : "r",
            "json" : "r",
            "pkl" : "rb",
            "nda" : "r"
        }
    force_pickled_meta = ["csv"] # file types in this list require their metadata files to be pickled
    columnwise_data_objects = ["csv"]

    @staticmethod
    def empty_root_metadata():
        return {'data_nodes' : {}, 'data_bulk_types' : {}, 'metadata_types' : {}}

    Disk_Jockey_Correspondent = Correspondent({"ID" : "DJ", "label" : "Disk Jockey", "color" : "yellow"}, verbosity_offset = 10)

    def __init__(self, storage_path):
        # storage_path is a string determining the subdirectory where all data is located

        self.storage_path = storage_path

        # Correspondence with Journal
        self.log = Disk_Jockey.Disk_Jockey_Correspondent

        self.data_nodes = {} # [data_group] = datum name
        self.is_data_initialised = {} # [data_group][datum_name] = was anything committed to the datum?
        self.data_bulks = {} # [data_group][datum_name] = some object
        self.data_bulk_types = {} # [data_group][datum_name] = how to interpret data object. Typically "csv" for structured datapoints
        self.metadata = {} # [data_group][datum_name] = {"metadatum" : ..., "metadatum" : ...}. Has to be JSON serializable
        self.metadata_types = {} # [data_group][datum_name] = metadata file extension. pkl if necessary; otherwise json

        self.column_datatypes = {} # For column-wise object types, this keeps the track of datatypes for each object. [data_group][header key] = type

        self.storage_path_is_safe = False # Whether there is a risk of overwriting stored data without probing it
        self.root_metadata_loaded = False # If there is metadata to load and has it been loaded yet

        # Check if subdirectory exists
        main_dir = Path(f"{self.storage_path}")
        if not main_dir.exists():
            self.storage_path_is_safe = True # There's nothing to overwrite!
            self.root_metadata_loaded = True # There is no root metadata to load, i.e. it's empty yet

        # Create subdirectory if not exists
        Path(f"{self.storage_path}").mkdir(parents=True, exist_ok=True)

        self.log.write(f"Disk Jockey initialised at {self.storage_path}", 3)


        # Maybe also have data_group_metadata, with one entry per data group? So the user doesn't have to remember what each data group is

    # ----------------- Directory name management --------------

    def make_dir_name_unique(self):
        # Appends "_ver_{n}" until not existing on disk
        n = 2
        proposed_dir_path = f"{self.storage_path}_ver_{n}"
        main_dir = Path(proposed_dir_path)
        while(main_dir.exists()):
            n += 1
            proposed_dir_path = f"{self.storage_path}_ver_{n}"
            main_dir = Path(proposed_dir_path)
        self.storage_path_is_safe = True # There's nothing to overwrite!
        self.root_metadata_loaded = True # Empty root metadata
        self.storage_path = proposed_dir_path
        # We need to create the node subdirectories
        main_dir.mkdir(parents=True, exist_ok=True)
        for data_group in self.data_nodes.keys():
            Path(f"{self.storage_path}/{data_group}").mkdir(parents=True, exist_ok=True)
        self.log.write(f"Updated storage path to '{self.storage_path}' to make it unique.", 5)
        # We write the current metadata file to the new directory
        self.update_root_metadata()

    def overwrite_existing_storage_guard(self):

        if (not self.storage_path_is_safe):

            if not self.log.ask_yes_no("WARNING: Saving to an existing data directory. Data may be overwritten. Proceed?", False):
                # Do not proceed--instead, we alter storage path to a unique string
                self.make_dir_name_unique()
            # In both cases, proceed and mark loading as safe
            self.storage_path_is_safe = True


    def create_data_nodes(self, data_nodes, r_meta = True):
        # data_nodes[data_group][datum_name] = datum_type
        #
        # If r_meta, we also update the root_metadata on disk.
        # This is usually only prevented when creating data nodes from a read
        # of the stored root_metadata file

        self.log.enter("Creating data nodes", 4)

        for data_group, data_setups in data_nodes.items():

            self.log.enter(f"Updating node '{data_group}'", 5)

            if data_group not in self.data_nodes.keys():
                # We add new data_group to all keys
                self.data_nodes[data_group] = []
                self.is_data_initialised[data_group] = {}
                self.data_bulks[data_group] = {}
                self.data_bulk_types[data_group] = {}
                self.metadata[data_group] = {}
                self.metadata_types[data_group] = {}
                self.column_datatypes[data_group] = {}

                # We create the proper subdirectory if not exists
                Path(f"{self.storage_path}/{data_group}").mkdir(parents=True, exist_ok=True)

                self.log.write("Node created!", 5)



            for datum_name, datum_type in data_setups.items():
                if datum_name not in self.data_nodes[data_group]:
                    self.data_nodes[data_group].append(datum_name)
                    self.is_data_initialised[data_group][datum_name] = False
                    self.data_bulks[data_group][datum_name] = None
                    self.data_bulk_types[data_group][datum_name] = datum_type
                    self.metadata[data_group][datum_name] = {}
                    self.metadata_types[data_group][datum_name] = "json"
                    if datum_type in Disk_Jockey.force_pickled_meta:
                        self.metadata_types[data_group][datum_name] = "pkl"

                    self.log.write(f"Registered data endpoint '{datum_name}' ({datum_type})", 5)

            self.log.exit()

        # Now we store the disk jockey metadata themselves, namely the node structure
        if r_meta:
            self.overwrite_existing_storage_guard()
            self.update_root_metadata()

        self.log.exit()

    def commit_datum_bulk(self, data_group, datum_name, datum_bulk, header_row = False):
        # Objects expected for given data types:
        #     "csv" : A list of lists, interpreted as a list of rows, or a list of dicts, with keys being the header items.
        #     "txt" : A string.
        #     "json" : Any object which can be dumped

        # We reject an empty submission
        if datum_bulk is None:
            return

        if isinstance(datum_bulk, np.ndarray):
            if datum_bulk.size == 0:
                return
        elif hasattr(datum_bulk, "__len__") and len(datum_bulk) == 0:
            return

        self.data_bulks[data_group][datum_name] = datum_bulk
        self.is_data_initialised[data_group][datum_name] = True
        if self.data_bulk_types[data_group][datum_name] in Disk_Jockey.columnwise_data_objects:
            # We store the column datatypes
            self.column_datatypes[data_group][datum_name] = {}
            if header_row:
                for i in range(len(datum_bulk[1])):
                    self.column_datatypes[data_group][datum_name][datum_bulk[0][i]] = type(datum_bulk[1][i])
            else:
                for column_key in datum_bulk[0].keys():
                    self.column_datatypes[data_group][datum_name][column_key] = type(datum_bulk[0][column_key])

        self.log.write(f"Commited datum bulk at {data_group}/{datum_name}", 5)

    def commit_metadatum(self, data_group, datum_name, metadatum):
        self.metadata[data_group][datum_name] = metadatum

        self.log.write(f"Commited metadatum at {data_group}/{datum_name}", 5)

    def commit_metadatum_point(self, data_group, datum_name, metadatum_point_name, metadatum_point_value):
        self.metadata[data_group][datum_name][metadatum_point_name] = metadatum_point_value

        self.log.write(f"Updated metadatum point '{metadatum_point_name}' at {data_group}/{datum_name}", 5)

    def set_metadatum_type(self, data_group, datum_name, metadatum_type, r_meta = True):
        self.metadata_types[data_group][datum_name] = metadatum_type

        if r_meta:
            self.overwrite_existing_storage_guard()
            self.update_root_metadata()

        self.log.write(f"Set metadatum type to '{metadatum_type}' at {data_group}/{datum_name}", 5)

    def datum_directory(self, data_group, datum_name):
        # Returns the datum directory as a path
        # Check for magical extensions (i.e. extensions not matching the bulk type)
        if self.data_bulk_types[data_group][datum_name] == "nda":
            file_extension = "csv"
        else:
            file_extension = self.data_bulk_types[data_group][datum_name]
        return(f"{self.storage_path}/{data_group}/{datum_name}.{file_extension}")

    def metadata_directory(self, data_group, datum_name):
        # Returns the directory to the metadata for the specific datum as a path
        return(f"{self.storage_path}/{data_group}/{datum_name}_meta.{self.metadata_types[data_group][datum_name]}")

    # -------------------------------------------------------------------------
    # ----------------------------- Write methods -----------------------------
    # -------------------------------------------------------------------------
    # Note: due to Secretary forcing the write mode to be 'wb', each f_write
    # function must handle encoding the write content to bytes.

    # ------------------------- Bulk writing methods --------------------------

    def f_bulk_write_txt(self, f, data_group, datum_name):
        f.write(str(self.data_bulks[data_group][datum_name]).encode("utf-8"))

    def f_bulk_write_csv(self, f, data_group, datum_name):
        col_keys = self.column_datatypes[data_group][datum_name].keys()

        text_f = io.TextIOWrapper(f, encoding="utf-8", newline="")

        try:

            if isinstance(self.data_bulks[data_group][datum_name][0], dict):
                # list of dicts
                datum_bulk_writer = csv.DictWriter(text_f, fieldnames = col_keys)
                datum_bulk_writer.writeheader()
                datum_bulk_writer.writerows(self.data_bulks[data_group][datum_name])
            else:
                # List of lists. Does it contain a header?
                datum_bulk_writer = csv.writer(text_f)

                is_there_header_row = True
                for col_key in col_keys:
                    if col_key not in self.data_bulks[data_group][datum_name][0]:
                        is_there_header_row = False
                        break
                if not is_there_header_row:
                    datum_bulk_writer.writerow(col_keys)

                datum_bulk_writer.writerows(self.data_bulks[data_group][datum_name])

            text_f.flush()

        finally:
            text_f.detach()

    def f_bulk_write_json(self, f, data_group, datum_name):
        try:
            serialized_data = json.dumps(self.data_bulks[data_group][datum_name], indent=2)
        except TypeError as exc:
            self.log.error(
                f"Failed to save datum at {data_group}/{datum_name}: data cannot be encoded as json."
            )
            raise

        f.write(serialized_data.encode("utf-8"))

    def f_bulk_write_pkl(self, f, data_group, datum_name):
        pickle.dump(self.data_bulks[data_group][datum_name], f)

    def f_bulk_write_nda(self, f, data_group, datum_name):
        array = self.data_bulks[data_group][datum_name]
        array_shape = list(array.shape)

        text_f = io.TextIOWrapper(f, encoding="utf-8")

        try:
            if len(array_shape) > 2:
                array = np.reshape(array, (array_shape[0], np.prod(array_shape[1:])))

            # Preventing storing integers in a later unparseable format
            if np.issubdtype(array.dtype, np.integer):
                np.savetxt(text_f, array, delimiter=",", fmt="%d")
            else:
                np.savetxt(text_f, array, delimiter=",")
            text_f.flush()

        finally:
            text_f.detach()

        # This write function also updates the metadata possessed by this instance of Disk Jockey
        self.commit_metadatum_point(data_group, datum_name, "nda_dtype", self.data_bulks[data_group][datum_name].dtype.name)
        self.commit_metadatum_point(data_group, datum_name, "nda_shape", array_shape)

    # Bulk writing dispatcher

    def f_bulk_write(self, data_group, datum_name):
        # Returns the proper write function to be given to Secretary based on the data bulk type and content
        if self.data_bulk_types[data_group][datum_name] == "txt":
            return functools.partial(self.f_bulk_write_txt, data_group = data_group, datum_name = datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "csv":
            return functools.partial(self.f_bulk_write_csv, data_group = data_group, datum_name = datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "json":
            return functools.partial(self.f_bulk_write_json, data_group = data_group, datum_name = datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "pkl":
            return functools.partial(self.f_bulk_write_pkl, data_group = data_group, datum_name = datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "nda":
            return functools.partial(self.f_bulk_write_nda, data_group = data_group, datum_name = datum_name)

    # ----------------------- Metadata writing methods ------------------------

    def f_meta_write_json(self, f, data_group, datum_name):
        try:
            serialized_data = json.dumps(self.metadata[data_group][datum_name], indent=2)
        except TypeError as exc:
            self.log.error(
                f"Failed to save datum at {data_group}/{datum_name}: data cannot be encoded as json."
            )
            raise

        f.write(serialized_data.encode("utf-8"))

    def f_meta_write_pkl(self, f, data_group, datum_name):
        pickle.dump(self.metadata[data_group][datum_name], f)

    # Metadata writing dispatcher

    def f_meta_write(self, data_group, datum_name):
        if self.metadata_types[data_group][datum_name] == "json":
            return functools.partial(self.f_meta_write_json, data_group = data_group, datum_name = datum_name)
        elif self.metadata_types[data_group][datum_name] == "pkl":
            return functools.partial(self.f_meta_write_pkl, data_group = data_group, datum_name = datum_name)

    # --------------------- Root metadata update methods ----------------------

    def root_metadata_directory(self):
        return f"{self.storage_path}/root_meta.json"

    def f_read_root_metadata_file(self, f):
        # Returns the loaded data
        return json.load(f)

    def f_update_root_metadata_file(self, loaded_data):
        for data_group, datum_names in self.data_nodes.items():
            loaded_data['data_nodes'][data_group] = datum_names
            loaded_data['data_bulk_types'][data_group] = {datum_name : self.data_bulk_types[data_group][datum_name] for datum_name in datum_names}
            loaded_data['metadata_types'][data_group] = {datum_name : self.metadata_types[data_group][datum_name] for datum_name in datum_names}
        return loaded_data

    def f_write_root_metadata_file(self, f, updated_data):
        serialized_data = json.dumps(updated_data, indent=2)
        f.write(serialized_data.encode("utf-8"))

    def update_root_metadata(self):
        # Reads data_nodes, data_bulk_types, and metadata_types from the disk.
        # Within that same lock, merges stored data with the local properties
        # and rewrites the file on the disk.

        Secretary.update_atomic(
                path = self.root_metadata_directory(),
                read_func = self.f_read_root_metadata_file,
                update_func = self.f_update_root_metadata_file,
                write_func = self.f_write_root_metadata_file,
                default = Disk_Jockey.empty_root_metadata()
            )

        self.log.write("Updated root metadata.", 5)


    # ------------------------------ Save datum -------------------------------

    def save_datum(self, data_group, datum_name):
        # data_group specifies subdirectory name.
        # datum_name specifies filename

        self.log.enter(f"Saving datum at {data_group}/{datum_name} to disk", 3)

        self.overwrite_existing_storage_guard()

        if self.is_data_initialised[data_group][datum_name]:
            # datum bulk
            datum_bulk_path = self.datum_directory(data_group, datum_name)
            with Secretary.file_lock(datum_bulk_path):
                Secretary.atomic_write(
                        path = datum_bulk_path, #Disk_Jockey.object_type_write_mode[self.data_bulk_types[data_group][datum_name]]
                        write_func = self.f_bulk_write(data_group, datum_name)
                    )

                # metadatum
                if self.data_bulk_types[data_group][datum_name] in Disk_Jockey.columnwise_data_objects:
                    # We also store the column datatypes
                    self.commit_metadatum_point(data_group, datum_name, "column_datatypes", self.column_datatypes[data_group][datum_name])
                if not (self.metadata[data_group][datum_name] is None or self.metadata[data_group][datum_name] == {}):
                    metadatum_path = self.metadata_directory(data_group, datum_name)
                    Secretary.atomic_write(
                            path = metadatum_path, #Disk_Jockey.object_type_write_mode[self.metadata_types[data_group][datum_name]]
                            write_func = self.f_meta_write(data_group, datum_name)
                        )

        else:
            self.log.warning("Datum not initialised.")

        self.log.exit()

    # Mutliplier

    def save_data(self, data_groups = None):
        # Saves all initialised data to disk
        # If data_groups is None, saves all data. If it is a list of data_group
        # names, only saves data from those data groups.
        if data_groups is None:
            self.log.write("Saving all data to disk.", 3)
            self.save_data(list(self.data_nodes.keys()))
        else:
            for data_group in data_groups:
                for datum_name in self.data_nodes[data_group]:
                    self.save_datum(data_group, datum_name)

    # -------------------------------------------------------------------------
    # ----------------------------- Read methods ------------------------------
    # -------------------------------------------------------------------------

    # ------------------------- Bulk reading methods --------------------------

    def f_bulk_read_txt(self, f, data_group, datum_name):
        self.commit_datum_bulk(data_group, datum_name, f.read())

    def f_bulk_read_csv(self, f, data_group, datum_name):
        datum_bulk_reader = csv.DictReader(f, delimiter=',', quotechar='"')
        datum_bulk_rows = []
        for row in datum_bulk_reader:
            sanitised_row = {}
            for key, obj in row.items():
                sanitised_row[key] = self.column_datatypes[data_group][datum_name][key](obj)
            datum_bulk_rows.append(sanitised_row)
        self.commit_datum_bulk(data_group, datum_name, datum_bulk_rows)

    def f_bulk_read_json(self, f, data_group, datum_name):
        try:
            self.commit_datum_bulk(data_group, datum_name, json.load(f))
        except json.decoder.JSONDecodeError:
            self.log.error(f"Failed to load datum at {data_group}/{datum_name}: loaded data cannot be decoded as json.")

    def f_bulk_read_pkl(self, f, data_group, datum_name):
        try:
            self.commit_datum_bulk(data_group, datum_name, pickle.load(f))
        except pickle.UnpicklingError:
            self.log.error(f"Failed to load datum at {data_group}/{datum_name}: loaded data cannot be decoded as pickle.")

    def f_bulk_read_nda(self, f, data_group, datum_name):
        array_shape = self.metadata[data_group][datum_name]["nda_shape"]
        dtype_str = self.metadata[data_group][datum_name]["nda_dtype"]

        raw_array = np.loadtxt(
            f,
            delimiter=",",
            dtype=np.dtype(dtype_str)
        )

        raw_array = np.asarray(raw_array).reshape(array_shape)

        """
        if dtype_str in ["int", "int64"]:
            raw_array = np.loadtxt(self.datum_directory(data_group, datum_name), delimiter = ",").astype(np.int64)
        else:
            raw_array = np.loadtxt(self.datum_directory(data_group, datum_name), delimiter = ",", dtype = np.dtype(dtype_str))
        if len(array_shape) > 2:
            raw_array = np.reshape(raw_array, array_shape)
        """

        self.commit_datum_bulk(data_group, datum_name, raw_array)

    # Bulk reading dispatcher

    def f_bulk_read(self, f, data_group, datum_name):
        if self.data_bulk_types[data_group][datum_name] == "txt":
            self.f_bulk_read_txt(f, data_group, datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "csv":
            self.f_bulk_read_csv(f, data_group, datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "json":
            self.f_bulk_read_json(f, data_group, datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "pkl":
            self.f_bulk_read_pkl(f, data_group, datum_name)
        elif self.data_bulk_types[data_group][datum_name] == "nda":
            self.f_bulk_read_nda(f, data_group, datum_name)

    # ------------------------------ Save datum -------------------------------

    def load_datum(self, data_group, datum_name):

        self.log.enter(f"Loading datum at {data_group}/{datum_name} from disk", 3)

        if self.is_data_initialised[data_group][datum_name]:
            self.log.warning(f"Overwriting an initialised data node at '{data_group}/{datum_name}' with data from disk.")

        datum_bulk_path = Path(self.datum_directory(data_group, datum_name))
        with Secretary.file_lock(datum_bulk_path):

            # metadata
            metadatum_path = Path(self.metadata_directory(data_group, datum_name))
            if metadatum_path.is_file():
                if self.metadata_types[data_group][datum_name] == "pkl":
                    with open(self.metadata_directory(data_group, datum_name), Disk_Jockey.object_type_read_mode[self.metadata_types[data_group][datum_name]]) as metadatum_file:
                        self.commit_metadatum(data_group, datum_name, pickle.load(metadatum_file))
                elif self.metadata_types[data_group][datum_name] == "json":
                    with open(self.metadata_directory(data_group, datum_name), Disk_Jockey.object_type_read_mode[self.metadata_types[data_group][datum_name]]) as metadatum_file:
                        self.commit_metadatum(data_group, datum_name, json.load(metadatum_file))

                if "column_datatypes" in self.metadata[data_group][datum_name].keys():
                    self.column_datatypes[data_group][datum_name] = self.metadata[data_group][datum_name]["column_datatypes"]

            if datum_bulk_path.is_file():
                with open(self.datum_directory(data_group, datum_name), Disk_Jockey.object_type_read_mode[self.data_bulk_types[data_group][datum_name]]) as datum_bulk_file:
                    self.f_bulk_read(datum_bulk_file, data_group, datum_name)

                # By convention, if we ever load an actual datum bulk, overwriting any
                # bulk with locally initialised data is considered safe
                self.storage_path_is_safe = True
            else:
                self.log.warning(f"Failed to load node at '{data_group}/{datum_name}' from disk: No such file.")

        self.log.exit()

    """
    def save_root_metadata(self):
        root_metadata = {
            "data_nodes" : self.data_nodes,
            "data_bulk_types" : self.data_bulk_types,
            "metadata_types" : self.metadata_types
            }

        with open(f"{self.storage_path}/root_meta.json", Disk_Jockey.object_type_write_mode["json"]) as metadatum_file:
            json.dump(root_metadata, metadatum_file, indent=2)
        self.log.write("Saved root metadata.", 5)
    """

    def load_root_metadata(self):
        root_metadata_path = self.root_metadata_directory()

        with Secretary.file_lock(root_metadata_path):
            raw_loaded_root_metadata = Secretary.file_read_or_default(
                    path = root_metadata_path,
                    read_func = lambda x : json.load(x),
                    default = Disk_Jockey.empty_root_metadata()
                )


        self.log.write("Loaded root metadata.", 5)
        self.root_metadata_loaded = True

        # We never overwrite the local data_nodes structure on collision
        loaded_root_metadata = Disk_Jockey.empty_root_metadata()
        for data_group in raw_loaded_root_metadata['data_nodes']:
            if data_group not in self.data_nodes:
                loaded_root_metadata['data_nodes'][data_group] = raw_loaded_root_metadata['data_nodes'][data_group]
                loaded_root_metadata['data_bulk_types'][data_group] = raw_loaded_root_metadata['data_bulk_types'][data_group]
                loaded_root_metadata['metadata_types'][data_group] = raw_loaded_root_metadata['metadata_types'][data_group]

        # We add data nodes which are not committed yet but exist on disk
        self.create_data_nodes(loaded_root_metadata["data_bulk_types"], r_meta = False)
        # We make sure loaded metadata types agree
        for data_group in loaded_root_metadata["metadata_types"].keys():
            for datum_name, metadata_type in loaded_root_metadata["metadata_types"][data_group].items():
                self.set_metadatum_type(data_group, datum_name, metadata_type, r_meta = False)


    def load_data(self, data_groups = None):
        # Loads all data from disk
        # If data_groups is None, loads all data. If it is a list of data_group
        # names, only loads data from those data groups.

        # We find all available data nodes
        if (not self.root_metadata_loaded):
            self.load_root_metadata()

        if data_groups is None:
            self.log.write("Loading all data from disk.", 3)
            data_groups = list(self.data_nodes.keys())

        for data_group in data_groups:
            for datum_name in self.data_nodes[data_group]:
                self.load_datum(data_group, datum_name)

