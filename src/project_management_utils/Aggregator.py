# -----------------------------------------------------------------------------
# ----------------------------- class Aggregator ------------------------------
# -----------------------------------------------------------------------------
# Aggregator collects data tagged by various labels; then, it allows the user
# to extract low-dimensional data by creating aggregation/selection procedures.
#
# Aggregation can propagate errors, but it assumes independence among combined
# parameters etc.

from .color import color
from .Journal import journal
from .Correspondent import Correspondent

from . import PMU_funcs

import numpy as np
import scipy as sp

import functools

str_list_delim = "', '"

class Aggregator_View():

    # Unique hash for aggregation tree leaf values
    _TREE_LEAF = object()

    def __init__(self, init_obj):
        if isinstance(init_obj, Aggregator):
            # View from Aggregator
            self.agg = init_obj

            # We copy the data, reserving a TOTAL_WEIGHT parameter.
            self.data = []
            for dp in self.agg.data:
                mirror_dp = dp.copy()
                mirror_dp["TOTAL_WEIGHT"] = 1
                self.data.append(mirror_dp)

            self.free_params = [p for p in self.agg.parameters.keys()]
        elif isinstance(init_obj, Aggregator_View):
            # copy of view
            self.agg = init_obj.agg
            self.data = []
            for dp in init_obj.data:
                self.data.append(dp.copy())
            self.free_params = init_obj.free_params.copy()

    def copy(self):
        # Returns an identical copy
        return Aggregator_View(self)

    # --------------------------- Internal methods ----------------------------

    def normalize_redundant_p(self, redundant_p, reserved_p = None):
        if redundant_p is None:
            redundant_p = []
        if reserved_p is None:
            reserved_p = []
        if not isinstance(redundant_p, list):
            redundant_p = [redundant_p]
        if not isinstance(reserved_p, list):
            reserved_p = [reserved_p]

        # Standard error catching

        if len(redundant_p) != len(set(redundant_p)):
            self.agg.log.error("Duplicate redundant parameters.")

        unknown = set(redundant_p) - set(self.free_params)
        if unknown:
            self.agg.log.error(f"Unknown or unavailable redundant parameters: '{str_list_delim.join(unknown)}'")

        unknown = set(reserved_p) - set(self.free_params)
        if unknown:
            self.agg.log.error(f"Unknown or unavailable reserved parameter: '{str_list_delim.join(unknown)}'.")

        conflicting = set(reserved_p).intersection(set(redundant_p))
        if conflicting:
            self.agg.log.error(f"Parameters marked as both redundant and reserved: '{str_list_delim.join(conflicting)}'.")

        for free_p in self.free_params:
            if free_p in reserved_p or free_p in redundant_p:
                continue
            if free_p in self.agg.parameters:
                if self.agg.parameters[free_p]["identifying"] == False:
                    redundant_p.append(free_p)
            elif free_p in self.agg.transformations:
                if self.agg.transformations[free_p]["identifying"] == False:
                    redundant_p.append(free_p)

        return redundant_p



    # --------------------- Output and debugging methods ----------------------

    def print_groups(self, redundant_p = None):
        # Groups by all params in redundant_p (can be a single param or a list). Prints the aggregation tree to output.
        # Steps in the aggregation tree which do not branch are contracted to save space.

        Aggregator.Aggregator_Correspondent.enter("Printing grouped data.")

        redundant_p = self.normalize_redundant_p(redundant_p)

        Aggregator.Aggregator_Correspondent.write("Grouping by the following parameters:")
        Aggregator.Aggregator_Correspondent.print_itemize({x : self.agg.label[x] for x in redundant_p})
        Aggregator.Aggregator_Correspondent.write("Data groups tagged by identifying parameters:")

        aggregation_tags = self.free_params.copy()
        for r_p in redundant_p:
            aggregation_tags.remove(r_p)

        aggregation_tree = {}
        for dp in self.data:
            #if any(dp[r_p] is None for r_p in redundant_p):
            #    continue

            cur_branch = aggregation_tree

            for fp in aggregation_tags:
                if dp[fp] not in cur_branch:
                    cur_branch[dp[fp]] = {}
                cur_branch = cur_branch[dp[fp]]

            # each leaf value is [{r_p : [min value, max value], ...}, total weight]
            if Aggregator_View._TREE_LEAF not in cur_branch:
                # uninitialised leaf
                cur_branch[Aggregator_View._TREE_LEAF] = [{}, dp["TOTAL_WEIGHT"]]
                for r_p in redundant_p:
                    cur_branch[Aggregator_View._TREE_LEAF][0][r_p] = [dp[r_p][0], dp[r_p][0]]
            else:
                cur_branch[Aggregator_View._TREE_LEAF][1] += dp["TOTAL_WEIGHT"]
                for r_p in redundant_p:
                    if PMU_funcs.less_than_with_none(dp[r_p][0], cur_branch[Aggregator_View._TREE_LEAF][0][r_p][0]):
                        cur_branch[Aggregator_View._TREE_LEAF][0][r_p][0] = dp[r_p][0]
                    if PMU_funcs.more_than_with_none(dp[r_p][0], cur_branch[Aggregator_View._TREE_LEAF][0][r_p][1]):
                        cur_branch[Aggregator_View._TREE_LEAF][0][r_p][1] = dp[r_p][0]
        if not aggregation_tree:
            Aggregator.Aggregator_Correspondent.write("Aggregator View empty.")
            return

        def get_keystring(p_name, p_val):
            # Turns parameter - value pair into a descriptive string
            if p_val is None:
                # We ignore
                return ""
            # We don't mention the error
            return f"{p_name}={p_val[0]}, "

        def commit_keystring(keystr):
            if keystr == "":
                return "[No params]"
            return keystr[:-2]

        def tree_leaf_descriptor(tree_leaf):
            # returns a string
            res = f"{tree_leaf[1]} datapoints"
            if len(redundant_p) == 0:
                return res
            res += "; "
            for r_p in redundant_p:
                res += f"{r_p} from {tree_leaf[0][r_p][0]} to {tree_leaf[0][r_p][1]}, "
            return res[:-2]
        # Now we compress the aggregation tree
        def compressor(cur_branch, cur_depth = 0, key_prefix = ""):
            if cur_depth == len(aggregation_tags):
                if key_prefix == "":
                    return tree_leaf_descriptor(cur_branch[Aggregator_View._TREE_LEAF])
                else:
                    return {key_prefix[:-2] : tree_leaf_descriptor(cur_branch[Aggregator_View._TREE_LEAF])}
            else:
                cur_p = aggregation_tags[cur_depth]
                if len(cur_branch.keys()) == 1:
                    # No branching, we compress
                    cur_p_val = list(cur_branch.keys())[0]
                    added_key_prefix = get_keystring(cur_p, cur_p_val)
                    return compressor(cur_branch[cur_p_val], cur_depth + 1, key_prefix + added_key_prefix)
                else:
                    res = {}
                    for k in cur_branch.keys():
                        res[commit_keystring(key_prefix + get_keystring(cur_p, k))] = compressor(cur_branch[k], cur_depth + 1)
                    return res
        output_obj = compressor(aggregation_tree) # standard print_itemize object

        #print(f"\n\n{output_obj}\n\n")

        Aggregator.Aggregator_Correspondent.print_itemize(output_obj)

        Aggregator.Aggregator_Correspondent.exit()

    # ---------------------- Aggregation static methods -----------------------

    @staticmethod
    def f_group_average(p_avg, weights):
        # If we passed a single datapoint, we reiterate it
        vals, errs = p_avg
        if len(vals) == 1:
            return (vals[0], errs[0])
        # For simplicity, we now ignore errs, as we assume they are artifacts of the distribution from which vals are sampled.
        avg_val = np.average(vals, weights = weights)
        err = np.sqrt(np.average((np.asarray(vals)-avg_val)**2, weights = weights)) # manual calc to keep track of weights
        return (avg_val, err)

    @staticmethod
    def f_group_trend(p_res, p_pop, weights, pop_trans):
        # If we passed a single datapoint, we reiterate it
        unsorted_res_vals, unsorted_res_errs = p_res
        unsorted_N, _ = p_pop

        # We sort the values by increasing population
        order = PMU_funcs.sort_order(unsorted_N)
        res_v = np.array([unsorted_res_vals[i] for i in order])
        res_e = np.array([unsorted_res_errs[i] for i in order])
        N = np.array([unsorted_N[i] for i in order])
        trans_N = pop_trans(N)

        res = sp.stats.linregress(trans_N, res_v)

        return (res.intercept, res.intercept_stderr)


    @staticmethod
    def f_group_trend_optimal_trim(p_res, p_pop, weights, pop_trans, min_pop):
        # If we passed a single datapoint, we reiterate it
        unsorted_res_vals, unsorted_res_errs = p_res
        unsorted_N, _ = p_pop

        # We sort the values by increasing population
        order = PMU_funcs.sort_order(unsorted_N)
        res_v = np.array([unsorted_res_vals[i] for i in order])
        res_e = np.array([unsorted_res_errs[i] for i in order])
        N = np.array([unsorted_N[i] for i in order])
        trans_N = pop_trans(N)

        i_cutoff = 0
        while (i_cutoff < len(N) and N[i_cutoff] < min_pop):
            i_cutoff += 1
        if i_cutoff == len(N):
            raise Exception(f"Population values never reached provided minimal population size {min_pop}")

        min_dtpts = 5 # at least 5 datapoints on which we fit

        res_ext_space = np.zeros(len(N) - i_cutoff - min_dtpts)
        res_ext_err_space = np.zeros(len(N) - i_cutoff - min_dtpts)

        for trim_i in range(i_cutoff, len(N) - min_dtpts):
            res = sp.stats.linregress(trans_N[trim_i:], res_v[trim_i:])
            res_ext_space[trim_i - i_cutoff] = res.intercept
            res_ext_err_space[trim_i - i_cutoff] = res.intercept_stderr

        final_guess_index = np.argmin(res_ext_err_space)
        final_guess = res_ext_space[final_guess_index]
        final_guess_err = res_ext_err_space[final_guess_index]

        return (final_guess, final_guess_err)

    # -------------------------- aggregation methods --------------------------

    def filter_by_param(self, p, val):
        # Only applicable to error-free parameters
        if p not in self.free_params:
            self.agg.log.error(f"Unknown filter parameter '{p}'.")
        self.free_params.remove(p)
        if val is None:
            # Only uninitialised values pass
            self.data = [dp for dp in self.data if dp[p] is None]
        else:
            self.data = [dp for dp in self.data if dp[p] is not None and dp[p][0] == val]
        for dp in self.data:
            del dp[p]

    def group_and_aggregate(self, p, redundant_p, f_group, res_label = None):
        # Groups by all params in redundant_p (can be a single param or a
        # list). Applies f_group to the values of p for each group.
        #
        # p is a list of length N; it is an ordered list of parameters which
        # are arguments to the aggregation function.
        #
        # f_group is a function which takes N + 1 arguments the following form:
        #   -N two-element tuples of the form (values, errors) corresponding to
        #    the argument parameters
        #   -weights: weight of each datapoint in the group
        #
        # All datapoints for which any parameter in p or redundant_p are
        # uninitialised are ignored.

        if not isinstance(p, list):
            p = [p]
        if not isinstance(redundant_p, list):
            redundant_p = [redundant_p]

        if not p:
            self.agg.log.error("At least one aggregation parameter is required.")

        for param in p:
            if param not in self.free_params:
                self.agg.log.error(f"Unknown aggregation parameter: '{param}'.")


        if len(p) != len(set(p)):
            self.agg.log.error("Duplicate aggregation parameters.")

        if len(set(p).intersection(set(redundant_p))) > 0:
            self.agg.log.error(f"Some parameters are listed as both aggregation params and redundant params (intersection: '{str_list_delim.join(set(p).intersection(set(redundant_p)))}').")

        for r_p in redundant_p:
            if r_p not in self.free_params:
                self.agg.log.error(f"Unknown redundant parameter: '{r_p}'.")

        if len(redundant_p) != len(set(redundant_p)):
            self.agg.log.error("Duplicate redundant parameters.")

        if res_label is None:
            # We label the result by the first element of p
            res_label = p[0]

        # New free params and aggregation tags

        aggregation_tags = [
            fp for fp in self.free_params
            if fp not in redundant_p and fp not in p
        ]

        if res_label in aggregation_tags:
            self.agg.log.error("Aggregation result label already registered as a non-aggregation, non-redundant parameter.")

        new_free_params = aggregation_tags.copy()
        new_free_params.append(res_label)

        aggregation_tree = {}
        for dp in self.data:
            if any(dp[param] is None for param in p):
                # This datapoint is uninitialised
                continue
            if any(dp[r_p] is None for r_p in redundant_p):
                continue

            cur_branch = aggregation_tree

            for fp in aggregation_tags:
                if dp[fp] not in cur_branch:
                    cur_branch[dp[fp]] = {}
                cur_branch = cur_branch[dp[fp]]

            # each leaf value is "TOTAL_WEIGHT" : [[param 1 vals, param 1 errs], ...], total weights]

            if "TOTAL_WEIGHT" not in cur_branch:
                # uninitialised leaf
                cur_branch["TOTAL_WEIGHT"] = []
                for i in range(len(p)):
                    cur_branch["TOTAL_WEIGHT"].append(([], []))
                cur_branch["TOTAL_WEIGHT"].append([])

            for i in range(len(p)):
                cur_branch["TOTAL_WEIGHT"][i][0].append(dp[p[i]][0])
                cur_branch["TOTAL_WEIGHT"][i][1].append(dp[p[i]][1])
            cur_branch["TOTAL_WEIGHT"][len(p)].append(dp["TOTAL_WEIGHT"])

        # Empty aggregation tree means no groups were initiated
        if not aggregation_tree:
            self.data = []
            self.free_params = new_free_params
            return

        # Now we unwrap the aggregation tree
        def unwrapper(cur_branch, cur_dp = None):
            if cur_dp is None:
                cur_dp = {}
            if len(cur_dp) == len(aggregation_tags):

                new_val, new_err = f_group(*cur_branch["TOTAL_WEIGHT"])
                cur_dp[res_label] = (new_val, new_err)
                cur_dp["TOTAL_WEIGHT"] = sum(cur_branch["TOTAL_WEIGHT"][len(p)])
                return [cur_dp]
            else:
                res = []
                for k in cur_branch:
                    new_dp = cur_dp.copy()
                    new_dp[aggregation_tags[len(cur_dp)]] = k
                    res.extend(unwrapper(cur_branch[k], new_dp))
                return res
        self.data = unwrapper(aggregation_tree)
        self.free_params = new_free_params

    def average_on_param(self, p, redundant_p):
        self.group_and_aggregate(p, redundant_p, Aggregator_View.f_group_average)

    def trend(self, p_res, p_pop, pop_trans = None, optimal_trim = False, min_pop = 10):
        if pop_trans is None:
            # We use the default transformation
            pop_trans = lambda x : 1.0 / np.sqrt(x)
        if optimal_trim:
            self.group_and_aggregate([p_res, p_pop], [], functools.partial(Aggregator_View.f_group_trend_optimal_trim, pop_trans = pop_trans, min_pop = min_pop))
        else:
            self.group_and_aggregate([p_res, p_pop], [], functools.partial(Aggregator_View.f_group_trend, pop_trans = pop_trans))


    def minimal_satisfying_datapoints_known_threshold(self, p, scoring_p, threshold):

        if p == scoring_p:
            self.agg.log.error("The aggregation and scoring parameters must be distinct.")
        if p not in self.free_params:
            self.agg.log.error(f"Unknown aggregation parameter: '{p}'.")
        if scoring_p not in self.free_params:
            self.agg.log.error(f"Unknown redundant parameter: '{scoring_p}'.")
        self.free_params.remove(scoring_p)

        aggregation_tags = self.free_params.copy()
        aggregation_tags.remove(p)

        aggregation_tree = {}
        for dp in self.data:
            if dp[p] is None or dp[scoring_p] is None:
                # This datapoint is uninitialised
                continue

            cur_branch = aggregation_tree

            for fp in aggregation_tags:
                if dp[fp] not in cur_branch:
                    cur_branch[dp[fp]] = {}
                cur_branch = cur_branch[dp[fp]]

            # each leaf value is [cur val of p, cur total weight]
            if p not in cur_branch:
                # uninitialised leaf
                cur_branch[p] = [None, None, None]

            if dp[scoring_p][0] >= threshold:
                if cur_branch[p][0] is None:
                    # Accept
                    cur_branch[p][0] = dp[p]
                    cur_branch[p][1] = dp["TOTAL_WEIGHT"]
                elif cur_branch[p][0][0] > dp[p][0]:
                    # Accept
                    cur_branch[p][0] = dp[p]
                    cur_branch[p][1] = dp["TOTAL_WEIGHT"]

        # Empty aggregation tree means no groups were initiated
        if not aggregation_tree:
            self.data = []
            return

        # Now we unwrap the aggregation tree. Each group already contains either the correct dp or a None value.
        def unwrapper(cur_branch, cur_dp = None):
            if cur_dp is None:
                cur_dp = {}
            if len(cur_dp) == len(aggregation_tags):

                if cur_branch[p][0] is None:
                    # Empty group
                    return []

                cur_dp[p] = cur_branch[p][0]
                cur_dp["TOTAL_WEIGHT"] = cur_branch[p][1]
                return [cur_dp]
            else:
                res = []
                for k in cur_branch.keys():
                    new_dp = cur_dp.copy()
                    new_dp[aggregation_tags[len(cur_dp)]] = k
                    res.extend(unwrapper(cur_branch[k], new_dp))
                return res
        self.data = unwrapper(aggregation_tree)


    def minimal_satisfying_datapoints(self, p, scoring_p, threshold = None):
        # p, scoring_p are numerical parameters.
        # This method
        #   1. groups data by forgetting p and scoring_p
        #   2. if threshold is not provided:
        #      2.1. in each group, finds the maximal value of scoring_p
        #      2.2. stores the minimum of those maximal values as the threshold
        #   3. in each group, keeps only the datapoint with the smallest value
        #      of p for which the value of scoring_p is not below the threshold
        # This allows us to compare minimal values of p required to bring the
        # scoring_p value over the threshold. The assumption is that increasing
        # p corresponds to increasing scoring_p, but this projection is not
        # required to be strictly monotone.
        #
        # Note: if a threshold is provided, groups which fail to contain any
        # datapoints with scoring_p value over the threshold are ignored.

        if threshold is not None:
            self.minimal_satisfying_datapoints_known_threshold(p, scoring_p, threshold)
            return

        if p == scoring_p:
            self.agg.log.error("The aggregation and scoring parameters must be distinct.")

        if p not in self.free_params:
            self.agg.log.error(f"Unknown aggregation parameter: '{p}'.")

        if scoring_p not in self.free_params:
            self.agg.log.error(f"Unknown redundant parameter: '{scoring_p}'.")
        self.free_params.remove(scoring_p)

        aggregation_tags = self.free_params.copy()
        aggregation_tags.remove(p)

        aggregation_tree = {}
        for dp in self.data:
            if dp[p] is None or dp[scoring_p] is None:
                # This datapoint is uninitialised
                continue

            cur_branch = aggregation_tree

            for fp in aggregation_tags:
                if dp[fp] not in cur_branch:
                    cur_branch[dp[fp]] = {}
                cur_branch = cur_branch[dp[fp]]

            # each leaf value is [vals of p (tupled), vals of scoring_p (only val), total weights]
            if p not in cur_branch:
                # uninitialised leaf
                cur_branch[p] = [[], [], []]
            cur_branch[p][0].append(dp[p])
            cur_branch[p][1].append(dp[scoring_p][0])
            cur_branch[p][2].append(dp["TOTAL_WEIGHT"])

        # Empty aggregation tree means no groups were initiated
        if not aggregation_tree:
            self.data = []
            return

        # We now find the threshold
        def threshold_finder(cur_branch, cur_dp = None):
            if cur_dp is None:
                cur_dp = {}
            if len(cur_dp) == len(aggregation_tags):
                return max(cur_branch[p][1])
            else:
                res = []
                for k in cur_branch.keys():
                    new_dp = cur_dp.copy()
                    new_dp[aggregation_tags[len(cur_dp)]] = k
                    res.append(threshold_finder(cur_branch[k], new_dp))
                return min(res)

        threshold = threshold_finder(aggregation_tree)

        # Now we unwrap the aggregation tree using the found threshold
        def unwrapper(cur_branch, cur_dp = None):
            if cur_dp is None:
                cur_dp = {}
            if len(cur_dp) == len(aggregation_tags):

                cur_best_i = None
                for i in range(len(cur_branch[p][0])):
                    if cur_branch[p][1][i] >= threshold:
                        if cur_best_i is None or cur_branch[p][0][cur_best_i][0] > cur_branch[p][0][i][0]:
                            cur_best_i = i
                if cur_best_i is None:
                    # No satisfying dp found in this group
                    return []

                cur_dp[p] = cur_branch[p][0][cur_best_i]
                cur_dp["TOTAL_WEIGHT"] = cur_branch[p][2][cur_best_i]
                return [cur_dp]
            else:
                res = []
                for k in cur_branch.keys():
                    new_dp = cur_dp.copy()
                    new_dp[aggregation_tags[len(cur_dp)]] = k
                    res.extend(unwrapper(cur_branch[k], new_dp))
                return res
        self.data = unwrapper(aggregation_tree)

    def apply_transformation(self, new_p):
        # Transforms old parameters into new parameter. If this is a reduction (projection), we automatically average the new parameter.
        if new_p not in self.agg.transformations.keys():
            self.agg.log.error(f"Unknown transformation: '{new_p}'. Available transformations: '{str_list_delim.join(list(self.agg.transformations.keys()))}'.")
        if new_p in self.free_params:
            self.agg.log.error(f"Transformation '{new_p}' already applied in this view.")
        for rp in self.agg.transformations[new_p]["p"]:
            if rp not in self.free_params:
                self.agg.log.error(f"Transforming parameter '{rp}' not present in the dataset.")
        for dp in self.data:
            if self.agg.transformations[new_p]["error_sensitive"]:
                cur_args = []
                for rp in self.agg.transformations[new_p]["p"]:
                    cur_args.append(dp[rp])
                    del dp[rp]

                if any(arg is None for arg in cur_args):
                    dp[new_p] = None
                else:
                    dp[new_p] = self.agg.transformations[new_p]["f"](*cur_args)
            else:
                cur_args = []
                for rp in self.agg.transformations[new_p]["p"]:
                    if dp[rp] is not None:
                        cur_args.append(dp[rp][0])
                    else:
                        cur_args.append(None)
                    del dp[rp]

                if any(arg is None for arg in cur_args):
                    dp[new_p] = None
                else:
                    dp[new_p] = (self.agg.transformations[new_p]["f"](*cur_args), 0)

        for rp in self.agg.transformations[new_p]["p"]:
            self.free_params.remove(rp)
        self.free_params.append(new_p)

        if len(self.agg.transformations[new_p]["p"]) > 1:
            self.average_on_param(new_p, []) # empty redundant_p is valid, since there may be automatic redundancy from deleting old parameters


    # -------------------------- Extracting the data --------------------------

    def get_data(self, p, sortby = None):
        # p is a list of parameters we want to keep.
        # We forget all other parameters. Redundancy remains untreated to allow
        # for greater control by the user.
        # The output is a dictionary where each member of p corresponds to a
        # a dict of numpy arrays of values and error values of this member,
        # with matching order between separate members of p.
        #
        # If sortby is provided as a name of a parameter, the data is sorted by
        # the value of that parameter

        if len(p) != len(set(p)):
            self.agg.log.error("Duplicate parameters requested.")

        output = {}
        if not isinstance(p, list):
            p = [p]
        for param in p:
            output[param] = {"v" : [], "e" : []}
        output["TOTAL_WEIGHT"] = []

        for dp in self.data:
            # If any of the values of members of p is None, we skup this dp.
            if any(dp[param] is None for param in p):
                continue

            for param in p:
                output[param]["v"].append(dp[param][0])
                output[param]["e"].append(dp[param][1])
            output["TOTAL_WEIGHT"].append(dp["TOTAL_WEIGHT"])

        if sortby is not None:
            if sortby not in p:
                self.agg.log.error("Sorting parameter must be present in requested parameters.")
            order = sorted(range(len(output[sortby]["v"])), key=output[sortby]["v"].__getitem__)
            for param in p:
                for a in ("v", "e"):
                    output[param][a] = [output[param][a][i] for i in order]
            output["TOTAL_WEIGHT"] = [output["TOTAL_WEIGHT"][i] for i in order]

        for param in p:
            output[param]["v"] = np.asarray(output[param]["v"])
            output[param]["e"] = np.asarray(output[param]["e"])
        output["TOTAL_WEIGHT"] = np.asarray(output["TOTAL_WEIGHT"])

        return output







class Aggregator():

    reserved_parameters = ["TOTAL_WEIGHT"]

    # Shared correspondent
    Aggregator_Correspondent = Correspondent({"ID" : "AGG", "label" : "Aggregator", "color" : ("cyan", False)}, verbosity_offset = 5)

    @classmethod
    def combine_aggregators(cls, list_of_aggregators):
        # Combines multiple instances of the class into a single large dataset, possibly with a larger parameter list
        res = cls()

        for i in range(len(list_of_aggregators)):
            res.register_parameters(list_of_aggregators[i].parameters, error_on_duplicate = False)
        for i in range(len(list_of_aggregators)):
            res.register_transformations(list_of_aggregators[i].transformations, error_on_duplicate = False)
        for i in range(len(list_of_aggregators)):
            res.add_data(list_of_aggregators[i].data)

        return res

    # Static descriptors

    @staticmethod
    def print_init_options():
        Aggregator.Aggregator_Correspondent.write("The following types for the initialisation object are recognised:")
        Aggregator.Aggregator_Correspondent.print_itemize({
            "None" : "Creates an empty Aggregator.",
            "Aggregator": "Copies the parameters and derived properties, but not the data (template initialisation)."
            })


    def __init__(self, init_obj = None):

        if init_obj is None:
            # New Aggregator from scratch

            # Each parameter corresponds to a dimension in the data vector space.
            self.parameters = {} # {param : {"label" : ..., "default" : ...}}

            # Data is stored as a 1D database of rows, where each row assigns a value to each parameter (column).
            self.data = []

            # Transformations are stored functions to derive new parameters from old ones
            self.transformations = {} # "new parameter" : {"p" : old parameters, "f" : transforming function, ...}

            # Unified human-readable labels
            self.label = {}

            # Correspondence with Journal
            self.log = Aggregator.Aggregator_Correspondent
            self.log.write("New Aggregator created.")
        elif isinstance(init_obj, Aggregator):
            # We copy an Aggregator's parameter and transformation list,
            # but not its data
            # (This is "creation from template")

            self.parameters = {}
            for param, p in init_obj.parameters.items():
                self.parameters[param] = p.copy()
            self.data = []
            self.transformations = {}
            for trans, t in init_obj.transformations.items():
                self.transformations[trans] = {
                        'p' : t['p'].copy(),
                        'f' : t['f'],
                        'label' : t['label'],
                        'error_sensitive' : t['error_sensitive'],
                        'identifying' : t['identifying']
                    }
            self.label = init_obj.label.copy()
            self.log = Aggregator.Aggregator_Correspondent

            self.log.enter("New Aggregator created from template.")
            self.print_description()
            self.log.exit()
        else:
            Aggregator.Aggregator_Correspondent.error(f"Unknown type of initialisation object for Aggregator {type(init_obj)}. Allowed types: None, Aggregator.")

    def template(self):
        # Creates a new Aggregator with the same properties etc
        return Aggregator(self)


    def print_description(self):
        # Prints parameters etc... but not data
        param_table_cells = []
        param_table_cols = ['label', 'default', 'derived properties', 'identifying?']
        param_table_rows = []

        for param, p in self.parameters.items():
            param_table_rows.append(param)
            der_p = []
            for trans, t in self.transformations.items():
                if param in t['p']:
                    der_p.append(trans)
            param_table_cells.append([p['label'], p['default'], ', '.join(der_p), p['identifying']])

        trans_table_cells = []
        trans_table_cols = ['label', 'parameters', 'error sensitive?', 'identifying?']
        trans_table_rows = []

        for trans, t in self.transformations.items():
            trans_table_rows.append(trans)
            trans_table_cells.append([t['label'], ', '.join(t['p']), t['error_sensitive'], t['identifying']])

        self.log.print_table("Parameters", param_table_cols, param_table_rows, param_table_cells, [1], align = 'c')
        self.log.print_table("Derived properties", trans_table_cols, trans_table_rows, trans_table_cells, align = 'c')

    # ------------------------ data correction methods ------------------------

    def complete_dp_from_params(self, dp):
        for param in self.parameters.keys():
            if param not in dp.keys():
                if self.parameters[param]["default"] is not None:
                    dp[param] = (self.parameters[param]["default"], 0)
                else:
                    # Missing value
                    dp[param] = None

    def complete_data_from_params(self):
        for dp in self.data:
            self.complete_dp_from_params(dp)


    # ------------ parameter/datapoint/transformation registration ------------

    def register_label(self, name, label):
        self.label[name] = label

    def register_parameter(self, name, label = None, default = None, identifying = True, error_on_duplicate = True):
        # name: short keystring identifying the parameter
        # label: human readable string description of the parameter
        # default: default value of the parameter if not assigned manually
        # identifying: if False, is treated as redundant autmatically by view
        if name in Aggregator.reserved_parameters:
            self.log.error(f"Parameter name '{name}' is reserved.")

        if name in self.parameters:
            if error_on_duplicate:
                self.log.error(f"Attempting registration of duplicate parameter '{name}'.")
            else:
                self.log.warning(f"Duplicate parameter '{name}' encountered. Skipping the reassignment.", 10)
                return

        # If no label is given, we just use the param name
        if label is None:
            label = name
        self.parameters[name] = {"label" : label, "default" : default, "identifying" : identifying}
        self.register_label(name, label)

        self.complete_data_from_params()

    def register_parameters(self, p, error_on_duplicate = True):
        # p is in the form {param : {"label" : ..., "default" : ...}}
        for p_name, p_props in p.items():
            self.register_parameter(p_name, p_props.get("label", None), p_props.get("default", None), p_props.get("identifying", True), error_on_duplicate = error_on_duplicate)


    def register_transformation(self, new_p, old_ps, f_trans, label = None, error_sensitive = False, identifying = True, error_on_duplicate = True):
        # new_p is name of new parameter
        # old_ps is list of old parameters which transform and thus are aggregated into new_p
        # f_trans is a function old_ps -> new_p
        #
        # If error_sensitive, each argument and the output have the form (val, err)
        # Otherwise, they are simply numerical values.
        if new_p in self.transformations.keys():
            if error_on_duplicate:
                self.log.error(f"Derived parameter '{new_p}' already registered with a transformation.")
            else:
                self.log.warning(f"Duplicate derived parameter '{new_p}' encountered. Skipping the reassignment.", 10)
                return
        if new_p in self.parameters.keys():
            self.log.error(f"Derived parameter '{new_p}' already present in registered parameters.")
        if new_p in Aggregator.reserved_parameters:
            self.log.error(f"Derived parameter '{new_p}' is already a reserved parameter.")

        if isinstance(old_ps, str):
            old_ps = [old_ps]
        else:
            old_ps = list(old_ps)

        if not old_ps:
            self.log.error("Transformation requires at least one argument.")

        if len(old_ps) != len(set(old_ps)):
            self.log.error("Duplicate transformation arguments.")

        if label is None:
            label = new_p

        self.transformations[new_p] = {"p" : old_ps, "f" : f_trans, "label" : label, "error_sensitive" : error_sensitive, "identifying" : identifying}
        self.register_label(new_p, label)

    def register_transformations(self, new_trans, error_on_duplicate = True):
        for new_p, new_p_props in new_trans.items():
            self.register_transformation(new_p, new_p_props["p"], new_p_props["f"], label = new_p_props["label"], error_sensitive = new_p_props.get("error_sensitive", False), identifying = new_p_props.get("identifying", True), error_on_duplicate = error_on_duplicate)


    def add_dp(self, dp):
        # Adds datapoint.
        # dp is in the form {param : polymorph object, ...}
        # where the polymorph object can take the following forms:
        #   -None. Missing value.
        #   -value. Error is assumed to be 0.
        #   -(value, error)
        #   -{"v": value, "e" : error}
        # This process brings the datapoint to the standard form 2 (+ 0).

        # First, we check if there are parameters which are not registered
        dp = dp.copy()
        for param in dp.keys():
            if param not in self.parameters.keys():
                self.register_parameters({param : {}})

        self.complete_dp_from_params(dp)

        # We standardise the form of dp
        std_dp = {}
        for param, val in dp.items():
            if val is None:
                # Missing value.
                std_dp[param] = None
            elif isinstance(val, dict):
                if "v" not in val:
                    self.log.error("Dictionary values forbidden; please flatten them into sequenced parameters.")
                std_dp[param] = (val["v"], val.get("e", 0))
            elif isinstance(val, tuple):
                if len(val) != 2:
                    self.log.error("Tuple values forbidden; please flatten them into sequenced parameters.")
                std_dp[param] = val
            else:
                std_dp[param] = (val, 0)
        self.data.append(std_dp)

    def add_data(self, new_data):
        for new_dp in new_data:
            self.add_dp(new_dp)

    # ----------------------- default value management ------------------------
    # Default values are very helpful: we can create an aggregator from
    # template and then set its default values to its manager's properties.

    def set_default_value(self, param, default):
        if param not in self.parameters:
            self.log.error(f"Unknown parameter: {param}. Failed to set default value.")
        self.parameters[param]["default"] = default

    def set_default_values(self, obj):
        # obj is a dictionary of the form {param : new default value}
        for param, default in obj.items():
            self.set_default_value(param, default)

    # ---------------------------- view management ----------------------------

    def create_view(self):
        return(Aggregator_View(self))

    # ------------------------ Aggregator composition -------------------------

    def __add__(self, other):
        return Aggregator.combine_aggregators([self, other])



